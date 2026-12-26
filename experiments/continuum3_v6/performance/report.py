"""Повтор свёртки T/P по первичным часам без запуска испытуемых."""

from collections import Counter, defaultdict
import gzip
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import median

from .streams import canonical, digest, TRIO


def records(path):
    with path.open("rb") as file:
        return [json.loads(row) for row in file]


def p95(values):
    if len(values) < 100 or min(values) <= 0:
        raise ValueError("insufficient valid writes for p95")
    return sorted(values)[math.ceil(.95 * len(values)) - 1]


def identify(row):
    return row["project"], row["block"], row["arm"]


def normalize(row, raw, stream, hashes):
    if not raw or len(raw) != len(stream):
        raise ValueError("incomplete raw rows")
    writes, groups = [], defaultdict(list)
    restart_durations = []
    seen = set()
    profile = defaultdict(Counter)
    for i, (ev, cmd) in enumerate(zip(raw, stream, strict=True)):
        if (ev["step"] != i or ev["hash"] != digest(cmd) or ev["action"] != cmd["op"]
                or digest(ev["result"]) != hashes[i] or ev["violations"] or ev["cost"] <= 0):
            raise ValueError(f"invalid event {i}")
        op = cmd["op"]
        ns = ev["cost"]
        if op == "reopen":
            restart_durations.append(ns)
        elif ns != ev["end"] - ev["start"]:
            raise ValueError("timer mismatch")
        if op in ("put", "withdraw"):
            writes.append(ns)
        if op == "select":
            category = "excluded" if any(r["action"] != "use" for r in ev["result"].get("rows", [])) else "included"
            if "error" in ev["result"]:
                category = "stale"
            label = "/".join([category, "past" if "at" in cmd else "head",
                              "repeat" if ev["hash"] in seen else "first"])
            groups[label].append(ns)
            seen.add(ev["hash"])
        if probe := ev.get("probe"):
            stats = profile[op]
            stats.update(probe["exclusive_ns"])
            stats.update(rows=probe["rows"], statements=probe["statements"], duration_ns=ns)
            if sum(probe["exclusive_ns"].values()) > ns:
                raise ValueError("nested timing mismatch")
        groups[op].append(ns)
    total = boot = 0
    expected_restarts = []
    for part, seg in enumerate(row["parts"]):
        start_cost = seg["ready"] - seg["launch"] - (seg["decoded"] - seg["reading"])
        if start_cost <= 0 or start_cost != seg["startup_ns"] or seg["exit"] or seg["error"]:
            raise ValueError("invalid process timing")
        total += seg["done"] - seg["start"] - seg["instrument_ns"]
        if part:
            boot += start_cost
            previous = row["parts"][part - 1]
            expected_restarts.append(previous["done"] - previous["closing"] + start_cost
                                     + seg["opened"] - seg["start"])
    if expected_restarts != restart_durations:
        raise ValueError("partial or mispriced restart")
    if row["wall_ns"] != total + boot or total <= 0:
        raise ValueError("wall mismatch")
    return dict(T=(total + boot) / len(raw), P=p95(writes), without_restart_load=total / len(raw),
                write_count=len(writes), assigned=len(raw), total=total + boot, restart_load=boot,
                latency={op: dict(count=len(seq), total=sum(seq), median=median(seq))
                         for op, seq in groups.items()}, profile=profile)


def summarize(out, export=False):
    manifest = json.loads((out / "manifest.json").read_bytes())
    for name, value in manifest["input_sha256"].items():
        if sha256((out / name).read_bytes()).hexdigest() != value:
            raise ValueError("input changed")
    schedule = records(out / "assignments.jsonl")
    trials = records(out / "trials.jsonl")
    streams = {p["project"]: p for p in records(out / "streams.jsonl")}
    refs = {r["project"]: r["step_sha256"] for r in records(out / "reference.jsonl")}
    keys = [identify(a) for a in schedule]
    if len(keys) != len(set(keys)) or keys != [identify(r) for r in trials]:
        raise ValueError("assignment mismatch")
    events = defaultdict(list)
    with gzip.open(out / "events.jsonl.gz", "rb") as f:
        for record in f:
            ev = json.loads(record)
            events[identify(ev)].append(ev)
    if events.keys() - set(keys):
        raise ValueError("unassigned events")
    estimates, failures, panels = [], [], []
    measures = defaultdict(lambda: defaultdict(list))
    for a, run in zip(schedule, trials, strict=True):
        project, block, arm = identify(a)
        stream = streams[project]["commands"]
        raw = events[identify(a)]
        if (any(run[name] != val for name, val in a.items()) or a["visible_sha256"] != digest(stream)
                or a["count"] != len(stream) or run["completed"] != len(raw)
                or any(ev[name] != val for ev in raw for name, val in a.items())):
            raise ValueError("trial does not match frozen input")
        if run["errors"]:
            if run["wall_ns"] is not None:
                raise ValueError("incomplete trial received a time")
            failures.append(dict(**a, completed=run["completed"], errors=run["errors"], first=run["first"]))
            continue
        estimate = normalize(run, raw, stream, refs[project])
        estimates.append(dict(**a, **estimate))
        measures[project][arm].append(estimate)
    status = dict(final=False, phase=manifest["phase"], assigned=len(schedule),
                  invalid=len(failures), valid=len(estimates))
    project_values = {}
    if not failures:
        for project, branches in measures.items():
            values = {arm: {k: median(pair[k] for pair in reps)
                            for k in ("T", "P", "without_restart_load")} for arm, reps in branches.items()}
            project_values[project] = values
            if manifest["phase"] != "check":
                continue
            if set(branches) != set(TRIO) or any(len(reps) != 6 for reps in branches.values()):
                raise ValueError("unbalanced pilot")
            for metric, field in (("II", "T"), ("II_guard", "P")):
                panels.append(dict(metric=metric, project=project, candidate="OPT", reference="FULL",
                                   a=values["OPT"][field], b=values["FULL"][field], violations=0))
    ratios = {}
    for a, b in (("OPT", "FULL"), ("FULL", "SQL"), ("OPT", "SQL"), ("SQL_no_LRU", "SQL")):
        if project_values and all(a in v and b in v for v in project_values.values()):
            ratios[a + "/" + b] = {
                k: math.exp(sum(math.log(v[a][k] / v[b][k]) for v in project_values.values()) / len(project_values))
                for k in ("T", "P", "without_restart_load")}
    report = dict(status=status, failures=failures, values=project_values, ratios=ratios, trials=estimates)
    if export:
        (out / "diagnostic.json").write_bytes(canonical(report))
        if panels:
            (out / "roster.json").write_bytes(canonical(dict(II=list(streams))))
            (out / "rows.jsonl").write_bytes(b"".join(canonical(p) + b"\n" for p in panels))
    return report


if __name__ == "__main__":
    import sys
    path = Path(sys.argv[1])
    recovered = summarize(path)
    if canonical(recovered) != (path / "diagnostic.json").read_bytes():
        raise SystemExit("different report")
    print(canonical(dict(recovered["status"], ratios=recovered["ratios"])).decode())
