"""Автономный пилот IV. Путь вывода должен быть новым."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
import tempfile
import time

from ..memory import provenance
from ..transport import digest, encode, sha256
from .controller import behavior, trial
from .projection import (
    DEMO_FILES, DEMO_TASK, demo_test, event, public_tree, queue_pair, require, visible,
)


# Имя ветви, бэкенд, политика. Порядок пары чередуется по индексу задачи.
ARMS = {
    "FULL": ("FULL", "FULL"), "SQL": ("SQL", "SQL"),
    "TEXT": ("TEXT", "TFIDF"), "EMPTY": ("NONE", "EMPTY"),
    "SAME_FULL": ("FULL", "SAME"), "SAME_SQL": ("SQL", "SAME"),
    "REVERSE": ("SQL", "REVERSE"), "NOTE": ("SQL", "NOTE"), "REPLACE": ("SQL", "REPLACE"),
}
DIAGNOSTICS = {"FREE_FULL": ("FULL", "FULL"), "FREE_SQL": ("SQL", "SQL")}
CORPUS_SHA = "544c687303559b9f1c9a7e00fd758e30377141bddec9f905c97deaa859ff4841"


def write(path: Path, rows):
    with path.open("xb") as stream:
        for record in rows:
            stream.write(encode(record) + b"\n")


def append(path, record):
    with path.open("ab") as stream:
        stream.write(encode(record) + b"\n")
        stream.flush()
        os.fsync(stream.fileno())


def child(request: dict):
    start = time.perf_counter_ns()
    run = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", __package__ + ".worker"],
                         input=encode(request), stdout=subprocess.PIPE, check=True, timeout=120)
    return dict(json.loads(run.stdout), exit=run.returncode, elapsed_ns=time.perf_counter_ns() - start)


def schedule(cases, demo: bool):
    for i, task in enumerate(cases):
        arms = ARMS | (DIAGNOSTICS if demo else {})
        order = list(arms)
        if i % 2:
            order[:2] = order[1::-1]
            order[4:6] = order[5:3:-1]
        for arm in order:
            backend, policy = arms[arm]
            yield {"project": task["project"], "case": task["case"], "repeat": 0, "arm": arm,
                   "snapshot": task["snapshot"], "panel": task["panel"], "split": task["split"],
                   "reader": "demo-edit" if demo else "offline-probe", "policy": policy,
                   "backend": backend, "input_sha256": digest(task)}


def measures(alternate: bool, log: list):
    rows = []
    for step in (1, 2):
        result = child(dict(operation="measure", alternate=alternate, step=step))
        obs = result.pop("observation")
        log.append(dict(step=step, alternate=alternate, **result, observation=obs))
        rows.append(obs)
    return rows


def history(item, observations, query, wheel, log):
    if item["backend"] == "NONE":
        return []
    expected = []
    with tempfile.TemporaryDirectory() as directory:
        for step in (1, 2, 3):
            req = dict(operation="run", step=step, directory=directory, backend=item["backend"],
                       wheel=wheel if item["backend"] == "FULL" else None)
            if step < 3:
                obs = observations[step-1]
                expected.append(event(obs, step))
                req.update(observation=obs)
            else:
                req.update(policy=item["policy"], query=query)
            result = child(req)
            selected = result.pop("selected")
            require(result["prefix_sha256"] == digest(expected), "restore differs from prefix")
            log.append(dict(step=step, result=result, selected_sha256=digest(selected),
                            visible_sha256=digest(obs if step < 3 else query),
                            action="ingest" if step < 3 else "select", violations=[]))
    return selected


def attempt(item, task, tree, test, observations, wheel, demo, queue):
    log = []
    records = history(item, observations, task["requirement"], wheel, log)
    view = visible(task, records)
    if demo and item["arm"] not in DIAGNOSTICS:
        queue.extend(queue_pair(task, item["arm"], view))
    start = time.perf_counter_ns()
    answer = trial(view, tree, test, demo)
    reader_ns = time.perf_counter_ns() - start
    trace = answer["trace"]
    summary = dict(visible_sha256=answer["visible_sha256"], visible_bytes=answer["visible_bytes"],
                   facts=[r["id"] for r in records], packet_sha256=digest(records),
                   first_probe=trace[0]["action_sha256"] if trace else None,
                   first_read=next((x["action_sha256"] for x in trace if x["action"] == "read"), None),
                   response_sha256=digest(behavior(answer)), proof=answer["proof"],
                   status=answer["result"]["status"], patch_sha256=answer["result"]["patch_sha256"])
    cost = dict(reader_ns=reader_ns, tools_ns=sum(t["cost_ns"] for t in trace),
                ingest_ns=sum(t["result"]["history_ns"] for t in log[:2]),
                retrieval_ns=sum(t["result"]["history_ns"] for t in log[2:]),
                processes_ns=sum(t["result"]["elapsed_ns"] for t in log),
                model_wait_ns=0, model_calls=0)
    return view, answer, summary, dict(chronology=log, reader_pid=answer["pid"],
                                      trace=trace, cost=cost, violations=[])


def contrast(a, b):
    return dict(same_facts=set(a["facts"]) == set(b["facts"]),
                same_order=a["facts"] == b["facts"],
                same_body=a["visible_sha256"] == b["visible_sha256"],
                same_probe=a["first_probe"] == b["first_probe"],
                same_read=a["first_read"] == b["first_read"],
                same_response=a["response_sha256"] == b["response_sha256"],
                same_patch=(a["patch_sha256"] == b["patch_sha256"]
                            if a["status"] == b["status"] == "submitted" else None))


def block(out, cases, index, wheel, demo, queue):
    planned = list(schedule(cases, demo))
    write(out / "assignments.jsonl", planned)
    measurements, comparisons = [], []
    for task in cases:
        if demo:
            tree, test = DEMO_FILES, demo_test
            shared = measures(False, measurements)
        else:
            from ..js_judge.visible import visible as visible_test
            tree = public_tree(index, task)
            test = lambda patch: visible_test(index.parent, task["case"], patch)
            shared = task["observations"]
        require(len(shared) == 2 and shared[0]["at"] <= shared[1]["at"], "invalid chronology")
        arms, controls = {}, {}
        for item in planned:
            if task["case"] != item["case"]:
                continue
            arm = item["arm"]
            identity = {k: item[k] for k in ("project", "case", "arm", "repeat", "snapshot")}
            observations = measures(arm == "FREE_SQL", measurements) if arm in DIAGNOSTICS else shared
            view, answer, summary, raw = attempt(item, task, tree, test, observations,
                                                 wheel, demo, queue)
            if arm.startswith("SAME_"):
                controls[arm] = (view, answer)
            arms[arm] = summary
            append(out / "submissions.jsonl", dict(identity, **answer["result"]))
            append(out / "events.jsonl", dict(identity, **raw, **summary))
        left, response = controls["SAME_FULL"]
        right, other = controls["SAME_SQL"]
        require(encode(left) == encode(right), "common policy changed packet")
        replay = trial(right, tree, test, demo, replay=response["responses"])
        require(behavior(response) == behavior(other) == behavior(replay), "response replay differs")
        comparisons.append(dict(project=task["project"], case=task["case"], split=task["split"],
                                panel=task["panel"], replay_sha256=digest(behavior(replay)),
                                natural=contrast(arms["FULL"], arms["SQL"]),
                                storage=contrast(arms["SAME_FULL"], arms["SAME_SQL"]),
                                retrieval=contrast(arms["SQL"], arms["SAME_SQL"]),
                                order=contrast(arms["SAME_SQL"], arms["REVERSE"]),
                                replace=contrast(arms["NOTE"], arms["REPLACE"]),
                                removal=contrast(arms["SAME_SQL"], arms["NOTE"]),
                                history=contrast(arms["FULL"], arms["EMPTY"])))
    if demo:
        write(out / "measurements.jsonl", measurements)
    write(out / "comparisons.jsonl", comparisons)
    seal = dict(count=len(planned), assignments_sha256=sha256((out / "assignments.jsonl").read_bytes()),
                submissions_sha256=sha256((out / "submissions.jsonl").read_bytes()))
    write(out / "seal.json", [seal])
    return seal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--index", type=Path, help="Публичный IV/1 index.json; иначе только синтетика")
    parser.add_argument("--wheel", help="Принятый 2.7.3; без аргумента — только разработка 2.7.2")
    args = parser.parse_args()
    version = provenance(args.wheel)
    out = args.out
    out.mkdir(parents=True, exist_ok=False)
    queue = []
    report = dict(utc=datetime.now(timezone.utc).isoformat(), wheel=version, state="owner_hold",
                  model_calls=0, model_results=None, python=platform.python_version(),
                  node=subprocess.check_output(["node", "--version"], text=True).strip(),
                  sqlite=sqlite3.sqlite_version)
    demo = out / "demo"
    demo.mkdir()
    report["demo"] = block(demo, [DEMO_TASK], None, args.wheel, True, queue)
    write(out / "queue-input.jsonl", queue)
    if args.index:
        data = args.index.read_bytes()
        require(sha256(data) == CORPUS_SHA, "IV/1 corpus changed; review before rerun")
        index = json.loads(data)
        require(index["schema"] == "IV/1", "unexpected schema")
        cases = index["cases"]
        require(cases and len({t["case"] for t in cases}) == len(cases), "invalid case list")
        report.update(index_sha256=CORPUS_SHA, projects=len({t["project"] for t in cases}),
                      real=block(out, cases, args.index, args.wheel, False, queue))
    write(out / "run.json", [report])
    print("IV offline", json.dumps({k: v for k, v in report.items() if k != "wheel"}))


if __name__ == "__main__":
    main()
