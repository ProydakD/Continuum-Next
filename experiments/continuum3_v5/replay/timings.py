"""V: пары из плана, отсчёты операций и независимые эталонные отпечатки."""

from collections import Counter, defaultdict
from statistics import median

import numpy as np

from .io import digest, keyed, keys, read, require, rows, same


def durability(path):
    controls = read(path)
    for branch in ("FULL", "SQL"):
        example = controls["examples"][branch]
        same(example["reply_sha256"], digest(controls["expected"]), branch, "example")
        same(example["step_sha256"], list(map(digest, controls["expected"])), branch, "steps")
    trials = keyed(controls["interruptions"], "phase", "branch")
    keys(trials, {(p, b) for p in ("before", "after") for b in ("FULL", "SQL")}, "kill controls")
    for (phase, branch), case in trials.items():
        same(case["exit"], 71 if phase == "before" else 72, phase, branch)
        same(case["failure"], None, phase, branch)
        same(case["observed"], case["expected"], phase, branch)
    return {f"{p}/{b}": {"acked": r["acked"], "exit": r["exit"], "answers": len(r["observed"])}
            for (p, b), r in sorted(trials.items())}


def timings(data, raw=None, packet=None):
    assignments, runs = data / "assignments/V", data / "runs/V"
    manifest = read(assignments / "manifest.json")
    lock = digest(manifest)
    roster = read(assignments / "roster.json")
    projects = keyed(rows(assignments / "projects.jsonl"), "project")
    keys(projects, roster, "V roster")
    pairs = read(assignments / "pairs.json")
    scheduled = [(p["project"], p["repeat"], b) for p in pairs for b in p["order"]]
    require(len(set(scheduled)) == len(scheduled) == len(roster) * 6, "V schedule")
    actual = keyed(rows(runs / "runs.jsonl"), "project", "repeat", "branch")
    keys(actual, scheduled, "V assignments")
    units = defaultdict(dict)
    latencies = defaultdict(list)
    totals = defaultdict(Counter)
    levels = defaultdict(list)
    for key in scheduled:
        p, repeat, branch = key
        plan = projects[p]
        row = actual[key]
        same(row["lock"], lock, key, "lock")
        same(row["failure"], None, key, "incomplete: no interval")
        same(row["input_sha256"], digest(plan["commands"]), key, "commands")
        same(row["input_sha256"], plan["input_sha256"], key)
        for i, (observed, expected) in enumerate(zip(row["step_sha256"], plan["step_sha256"], strict=True)):
            same(observed, expected, key, "reply", i)
        same(row["reply_sha256"], plan["reference_sha256"], key, "stream")
        same(row["physical"]["integrity"], [["ok"]], key)
        segments = row["segments"]
        ops = len(plan["commands"])
        same(ops, plan["operations"], p)
        same(row["answers"] + len(segments) - 1, ops, key, "reopen")
        elapsed = sum(s["elapsed_ns"] for s in segments) + sum(s["startup_ns"] for s in segments[1:])
        same(elapsed, row["elapsed_ns"], key)
        require(elapsed > 0, key)
        totals[branch]["elapsed_ns"] += elapsed
        totals[branch]["operations"] += ops
        totals[branch]["replies"] += row["answers"]
        totals[branch]["reopens"] += len(segments) - 1
        totals[branch]["cpu_ns"] += row["cpu_ns"]
        commands = iter(plan["commands"])
        for j, seg in enumerate(segments):
            if j:
                same(next(commands)["op"], "reopen", key)
            counts = Counter()
            for ns in seg["nanos"]:
                op = next(commands)["op"]
                counts[op] += 1
                latencies[f"{branch}/{op}"].append(ns)
            same(counts, seg["count"], key)
            if branch == "FULL":
                same(seg["native"]["version"], "2.7.2", key)
                for k in ("store_ns", "adapter_ns"):
                    totals[branch][k] += seg["native"][k]
        levels[p, branch].append(elapsed)
    profiles = {}
    for p, plan in projects.items():
        n = plan["operations"]
        profiles[p] = plan["profile"]
        unit = dict(n=n * 3, candidate="FULL", baseline="SQL")
        for arm, branch in zip("ab", ["FULL", "SQL"]):
            observed = levels[p, branch]
            same(len(observed), 3, p, branch)
            unit[arm] = median(observed) / 1e6 / n
            unit[arm + "_sum"] = sum(observed) / 1e6
        units[p] = unit
    quantiles = {op: dict(n=len(seq), ns=np.quantile(seq, [.5, .95, .99]).tolist())
                 for op, seq in latencies.items()}
    return dict(V=units), dict(branches=totals, pairs=len(pairs), profiles=profiles,
                               operation_quantiles=quantiles, recovery=durability(runs / "durability.json"))
