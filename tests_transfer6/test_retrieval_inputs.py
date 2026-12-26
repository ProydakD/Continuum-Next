"""Контроль открытых входов V без обращения к индексу участника."""

import argparse
from collections import Counter
import json
from pathlib import Path

from experiments.continuum3_v6.oracle.retrieval import certificate
from experiments.continuum3_v6.retrieval.selection import digest, pack
from experiments.continuum3_v6.worlds import generate


def inspect_pair(primary, guard):
    left, right = primary["visible"], guard["visible"]
    events, query = left["events"], left["query"]
    if query != right["query"] or len(events) != len(right["events"]):
        raise ValueError("unmatched query")
    pivot, = [i for i, (a, b) in enumerate(zip(events, right["events"])) if a != b]
    if right["events"][pivot] != dict(events[pivot], active=False):
        raise ValueError("not a single deactivation")
    proof = certificate(events, query)
    options = proof["solutions"]
    if not options or not all(events[pivot]["id"] in option for option in options):
        raise ValueError("not a common prerequisite")
    if certificate(right["events"], query)["solutions"]:
        raise ValueError("remaining alternative")
    valid = set(proof["supports"])
    positions = [pos+1 for pos, event in enumerate(events) if event["id"] in valid]
    exact_text = [r for r in events if r["text"] == query["text"]]
    same_path = [r for r in exact_text if r["source"] == query["source"] and r["field"] == query["field"]]
    sessions = Counter(r["session"] for r in events)
    return dict(project=primary["project"], case=primary["case"], guard=guard["case"], cell=primary["cell"],
                main_hash=digest(left), guard_hash=digest(right), pivot=pivot+1, roots=positions,
                literal=len(exact_text), same_path_literal=len(same_path),
                valid_literal=sum(r["id"] in valid for r in exact_text), solutions=len(options),
                distinct_runs=len({r["run"] for r in proof["supports"].values()}),
                session_frequency=[sessions[events[pos-1]["session"]] for pos in positions])


def inspect(checks=1):
    for split, index in [("dev", 0), *(("check", i) for i in range(checks))]:
        tasks = generate("V", split, index)
        for task in tasks:
            if task["panel"] == "main":
                guard, = [t for t in tasks if t["pair"] == task["pair"] and t["panel"] == "guard"]
                yield dict(split=split, **inspect_pair(task, guard))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Аудит открытых заданий серии V")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--checks", type=int, default=1)
    args = parser.parse_args()
    if args.checks < 1:
        parser.error("at least one check project")
    out = args.out
    out.mkdir(exist_ok=True, parents=True)
    report = list(inspect(args.checks))
    assigned = out / "cases.jsonl"
    if assigned.is_file():
        with assigned.open("rb") as stream:
            hashes = {r["case"]: r["visible_hash"] for r in map(json.loads, stream) if r["size"] == 65536}
        if len(hashes) != 2 * len(report):
            raise ValueError("unexpected number of visible views")
        for row in report:
            if (row["main_hash"], row["guard_hash"]) != (hashes[row["case"]], hashes[row["guard"]]):
                raise ValueError("candidate inputs differ from generated views")
    with (out / "lexical.json").open("xb") as file:
        file.write(pack(report) + b"\n")
    print("Pairs checked:", len(report))
