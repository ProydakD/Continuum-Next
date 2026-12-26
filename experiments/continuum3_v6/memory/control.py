"""Регрессия Journal/1: открытый пример и назначения Transfer5. Это не тайминг II."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from functools import partial
import gzip
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter_ns

from . import Journal, provenance
from .journal import _json

ROOT = Path(__file__).resolve().parents[3]
OLD = ROOT / "artifacts/continuum3-v5"
ASSIGNMENTS = "assignments/V/projects.jsonl"
EXPECTED = "776c7b55d7e1c1e09b8024a255ba9e9f3dde11c66b10977964fbc639ca1905f2"
ARMS = ("FULL", "SQL", "SQL_no_LRU", "spec")


def digest(value):
    return sha256(_json(value).encode()).hexdigest()


def write_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as log:
        log.write(_json(value) + "\n")


def old_projects():
    raw = (OLD / ASSIGNMENTS).read_bytes()
    signature = f"{EXPECTED}  {ASSIGNMENTS}"
    if sha256(raw).hexdigest() != EXPECTED or signature not in (OLD / "SHA256SUMS").read_text("utf-8").splitlines():
        raise ValueError("unexpected Transfer5 assignments")
    rows = [json.loads(line) for line in raw.splitlines()]
    if len({r["project"] for r in rows}) != 72 or len(rows) != 72:
        raise ValueError("expected 72 distinct assignments")
    if sum(len(r["step_sha256"]) for r in rows) != 10368:
        raise ValueError("expected 10368 answers")
    for row in rows:
        if digest(row["commands"]) != row["input_sha256"]:
            raise ValueError("bad command hash: " + row["project"])
    return rows


def open_project(kit, out):
    command = [sys.executable, "-I", "-S", "-B", "-X", "utf8", "tools/check_i_iii.py"]
    check = subprocess.run(command, cwd=kit, capture_output=True, check=False)
    write_json(out / "kit-check.json", dict(command=["python", *command[1:]], exit=check.returncode,
               stdout=check.stdout.decode(), stderr=check.stderr.decode()))
    check.check_returncode()
    expected = json.loads((kit / "evidence/open-i-iii.json").read_bytes())["II"]
    if json.loads(check.stdout)["II"] != expected:
        raise ValueError("kit result differs from saved example")
    if len(expected["commands"]) != 20 or len(expected["step_sha256"]) != 19:
        raise ValueError("unexpected kit example size")
    return dict(project="open-II", commands=expected["commands"], input_sha256=digest(expected["commands"]),
                step_sha256=expected["step_sha256"], reference_sha256=expected["reply_sha256"])


def check_project(factory, row, work, arm):
    """Фабрика принимает путь БД. Для последовательной спецификации factory=None."""
    db = work / "one.db"
    start = perf_counter_ns()
    if factory:
        journal = factory(db)
    else:
        from ..oracle import Journal as Spec
        journal = Spec()
    events, answers = [], []
    reopens = 0
    failed = []
    try:
        for index, command in enumerate(row["commands"], 1):
            t0 = perf_counter_ns()
            op = command["op"]
            if op == "reopen":
                if factory:
                    journal.close()
                    journal = factory(db)
                else:
                    journal = journal.reopen()
                reopens += 1
                result = None
            elif op in ("put", "withdraw"):
                result = journal.apply(command)
            else:
                result = journal.query(command)
            duration = perf_counter_ns() - t0
            violations = []
            if op != "reopen":
                if digest(result) != row["step_sha256"][len(answers)]:
                    violations.append("step_sha256")
                    failed.append(index)
                answers.append(result)
            events.append(dict(project=row["project"], case="Journal/1", arm=arm, step=index,
                               visible_sha256=digest(command), action=op, result=result,
                               cost={"ns": duration}, violations=violations))
    finally:
        if factory:
            journal.close()
    actual = digest(answers)
    return dict(project=row["project"], arm=arm, answers=len(answers), reopens=reopens,
                elapsed_ns=perf_counter_ns() - start, reply_sha256=actual,
                expected_sha256=row["reference_sha256"], mismatches=failed,
                ok=not failed and actual == row["reference_sha256"]
                and len(answers) == len(row["step_sha256"])), events


def _worker(job):
    row, arm, out, wheel = job
    if arm == "FULL":
        factory = partial(Journal, wheel=wheel)
    elif arm == "OPT":
        from ..performance.prototype import Optimized
        factory = partial(Optimized, wheel=wheel)
    elif arm in ("SQL", "SQL_no_LRU"):
        from ..sql import Journal as SQL
        factory = partial(SQL, cache_size=0 if arm == "SQL_no_LRU" else 128)
    elif arm == "spec":
        factory = None
    else:
        raise ValueError(arm)
    with tempfile.TemporaryDirectory(dir=out) as folder:
        summary, events = check_project(factory, row, Path(folder), arm)
        return summary, "".join(_json(event) + "\n" for event in events).encode()


def check_saved(out, inputs, arms):
    """Чтение с диска: полнота назначений, все ответы, хеши массива, отсутствие хвоста."""
    counts = dict(assignments=0, events=0, replies=0)
    with gzip.open(out / "events.jsonl.gz", "rb") as raw, \
            (out / "assignments.jsonl").open("rb") as assignments, \
            (out / "projects.jsonl").open("rb") as projects:
        for row in inputs:
            for arm in arms:
                token = row["project"], arm
                planned = json.loads(next(assignments))
                recorded = json.loads(next(projects))
                for item in (planned, recorded):
                    if (item["project"], item["arm"]) != token:
                        raise RuntimeError(f"wrong assignment: {token}")
                if planned["visible_sha256"] != digest(row["commands"]):
                    raise RuntimeError(f"wrong input: {token}")
                counts["assignments"] += 1
                replies = []
                for i, command in enumerate(row["commands"], 1):
                    entry = json.loads(next(raw))
                    if ((entry["project"], entry["arm"]) != token or entry["step"] != i
                            or entry["action"] != command["op"] or entry["visible_sha256"] != digest(command)
                            or entry["violations"]):
                        raise RuntimeError(f"wrong step: {token} #{i}")
                    counts["events"] += 1
                    if command["op"] == "reopen":
                        if entry["result"] is not None:
                            raise RuntimeError(f"unexpected reopen answer: {token}")
                    else:
                        replies.append(entry["result"])
                        counts["replies"] += 1
                if ([digest(reply) for reply in replies] != row["step_sha256"]
                        or digest(replies) != row["reference_sha256"]
                        or digest(replies) != recorded["reply_sha256"]):
                    raise RuntimeError(f"wrong saved replies: {token}")
        if any(f.read(1) for f in (raw, assignments, projects)):
            raise RuntimeError("unexpected extra rows")
    return counts


def sources(opt_only):
    base = Path(__file__).parent.parent
    names = ["memory/__init__.py", "memory/journal.py", "memory/control.py", "memory/wheel.py"]
    if opt_only:
        names.append("performance/prototype.py")
    else:
        names += ["oracle/__init__.py", "oracle/journal.py", "sql/__init__.py", "sql/journal.py", "sql/index.py"]
    return {name: sha256((base / name).read_bytes()).hexdigest() for name in names}


def run(kit, out, wheel, jobs, opt_only=False):
    out.mkdir(parents=True, exist_ok=False)
    started = datetime.now(timezone.utc).isoformat()
    before = sources(opt_only)
    write_json(out / "sources.json", before)
    inputs = [open_project(kit, out), *old_projects()]
    write_json(out / "wheel.json", provenance(wheel))
    arms = ("OPT",) if opt_only else ARMS
    schedule = [(row, arm, out, wheel) for row in inputs for arm in arms]
    with (out / "assignments.jsonl").open("x", encoding="utf-8", newline="\n") as log:
        for row, arm, _, _ in schedule:
            log.write(_json(dict(project=row["project"], arm=arm, case="Journal/1",
                                 visible_sha256=row["input_sha256"], operations=len(row["commands"]))) + "\n")
    summary = {}
    with ProcessPoolExecutor(max_workers=jobs) as pool, \
            (out / "projects.jsonl").open("x", encoding="utf-8", newline="\n") as ledger, \
            gzip.open(out / "events.jsonl.gz", "xb", compresslevel=4) as raw:
        for n, (record, events) in enumerate(pool.map(_worker, schedule), 1):
            raw.write(events)
            ledger.write(_json(record) + "\n")
            ledger.flush()
            if n % (len(arms) * 6) == 0:
                print(f"{n}/{len(schedule)}", file=sys.stderr, flush=True)
            case = "open" if record["project"] == "open-II" else "T5"
            series = summary.setdefault(case, {}).setdefault(record["arm"],
                dict(projects=0, answers=0, reopens=0, failures=[]))
            for key in ("answers", "reopens"):
                series[key] += record[key]
            series["projects"] += 1
            if not record["ok"]:
                series["failures"].append(record["project"])
    result = dict(branches=summary, workers=jobs, old_assignments_sha256=EXPECTED, started_utc=started,
                  finished_utc=datetime.now(timezone.utc).isoformat(), same_sources=before == sources(opt_only),
                  reopen="file reopened in same interpreter; spec replays prefix",
                  comparison="functional regression only", version=provenance(wheel)["version"])
    write_json(out / "summary.json", result)
    print(_json(result), flush=True)
    if any(entry["failures"] for panel in summary.values() for entry in panel.values()):
        raise RuntimeError("answer mismatch (see projects.jsonl)")
    counts = check_saved(out, inputs, arms)
    write_json(out / "reread.json", counts)
    print(_json(counts), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--opt-only", action="store_true")
    parser.add_argument("--jobs", default=3, type=int, choices=range(1, 9))
    run(**vars(parser.parse_args()))


if __name__ == "__main__":
    main()
