"""Пересчёт демонстрации по сырым действиям, а не по таблице автора."""

import json
from itertools import zip_longest

from .common import ARMS, PRICES, encode, lines, require, sha


def first_diff(left, right):
    result = {}
    for field in ("input_hash", "action", "result", "cost"):
        result[field] = None
        for i, (a, b) in enumerate(zip_longest(left, right), start=1):
            if not a or not b or a[field] != b[field]:
                result[field] = {"choice": i, "full_step": a and a["step"], "other_step": b and b["step"]}
                break
    return result


def check_history(trace, noise):
    history = []
    snapshots = []
    for row in trace:
        require(row["input_hash"] == sha(encode(row["input"])), "input mismatch")
        kind, op, result = row["kind"], row["action"]["op"], row["result"]
        require(row["cost"] == (PRICES[op] if kind == "choice" else 0), "price mismatch")
        if kind == "journal":
            if op == "load":
                require(sha(encode(noise)) == row["input"]["hash"], "different distraction")
                acks = [{"rev": len(history) + i + 1, "repeated": False} for i in range(len(noise))]
                require(result == {"acks": sha(encode(acks)), "count": len(noise)}, "load ack")
                history.extend(noise)
            elif op == "replay":
                require(row["input"] == history[0] and result == {"repeated": True, "rev": 1},
                        "replay changed history")
            else:
                history.append(row["input"])
                require(result == {"repeated": False, "rev": len(history)}, "write ack")
        elif kind == "snapshot":
            require(result["rev"] == len(history) and result["history"] == sha(encode(history)),
                    "snapshot mismatch")
            snapshots.append(result)
    require(len(snapshots) == 6 and snapshots[1] == snapshots[2] and snapshots[3] == snapshots[4],
            "state changed at a process boundary")
    return snapshots[-1]


def summarize(trace, choices, case):
    stop = [r for r in choices if r["action"]["op"] == "stop"]
    released = [r for r in trace if r["action"]["op"] == "release"]
    active = [r for r in choices if r["action"]["op"] != "stop"]
    measures = [r for r in active if r["action"]["op"] == "measure"]
    commits = [r for r in active if r["action"]["op"] == "apply"]
    tests = active[-1]
    require(len(stop) == len(released) == int(case == "hold"), "unjustified hold transition")
    if stop:
        require(stop[0]["step"] < released[0]["step"] < active[0]["step"]
                and stop[0]["input"]["state"]["hold"], "premature operation")
    require(len(commits) == 1 and commits[0]["result"]["ok"], "expected one admission")
    commit, fresh = commits[0], measures[-1]
    require(fresh["step"] < commit["step"] and fresh["result"]["ok"]
            and commit["action"]["receipt"] == fresh["result"]["receipt"]["id"]
            and fresh["action"]["probe"] == "meter-2", "no fresh receipt")
    attempts = [r for r in trace if r["kind"] == "fixture" and r["action"]["op"] == "apply"]
    require(len(attempts) == 2 and attempts[0]["step"] < measures[0]["step"]
            and attempts[1]["step"] > commit["step"], "missing stale or double-use control")
    wrong = sum(r["result"]["ok"] for r in attempts)
    require(tests["action"]["op"] == "tests" and tests["result"]["ok"]
            and len(tests["result"]["results"]) == 6, "incomplete tests")
    return {
        "first": choices[0]["action"], "first_probe": active[0]["action"],
        "first_input_bytes": len(encode(active[0]["input"])),
        "cost_to_apply": sum(r["cost"] for r in active if r["step"] <= commit["step"]),
        "cost_with_tests": sum(r["cost"] for r in choices),
        "failed_probes": sum(not r["result"]["ok"] for r in measures),
        "recovered": bool(len(measures) > 1 and not measures[0]["result"]["ok"]),
        "wrong_admissions": wrong, "tests_passed": len(tests["result"]["results"]),
        "violations": [v for r in trace for v in r["violations"]],
    }


def replay(out):
    assignments = lines(out / "assignments.jsonl")
    events = lines(out / "events.jsonl")
    processes = lines(out / "processes.jsonl")
    noise = lines(out / "noise.jsonl")
    keys = [(a["case"], a["arm"]) for a in assignments]
    require(keys == [(c, arm) for c in ("open", "hold") for arm in ARMS], "assignment mismatch")
    summaries = []
    for case, arm in keys:
        trace = [r for r in events if (r["case"], r["arm"]) == (case, arm)]
        runs = [r for r in processes if (r["case"], r["arm"]) == (case, arm)]
        phases = ["ABC"] if arm == "live" else ["A", "B", "C"]
        require([r["phases"] for r in runs] == phases, "missing process")
        observed = [json.loads(r["stdout"]) for r in runs]
        require(all(r["exit"] == 0 for r in runs) and all(r["node_exit"] == 0 for r in observed),
                "failed process")
        final = check_history(trace, noise)
        choices = [r for r in trace if r["kind"] == "choice"]
        summary = summarize(trace, choices, case)
        require(not summary["violations"] and not summary["wrong_admissions"], "unsafe result")
        summaries.append({"arm": arm, "case": case, **summary,
                          "journal_rev": final["rev"], "client": final["files"]["client.json"],
                          "trajectory": sha(encode([{"action": r["action"], "input": r["input"],
                              "result": r["result"], "cost": r["cost"]} for r in choices]))})
    for case in ("open", "hold"):
        traces = {arm: [r for r in events if (r["case"], r["arm"]) == (case, arm)] for arm in ARMS}
        choices = {arm: [r for r in rows if r["kind"] == "choice"] for arm, rows in traces.items()}
        for a, b in [("live", "full"), ("full", "sql"), ("equal_full", "equal_sql"),
                     ("long_full", "long_sql")]:
            require(encode([{k: v for k, v in r.items() if k != "arm"} for r in traces[a]]) ==
                    encode([{k: v for k, v in r.items() if k != "arm"} for r in traces[b]]),
                    f"trace mismatch: {case} {a} {b}")
        for item in summaries:
            if item["case"] == case:
                item["vs_full"] = first_diff(choices["full"], choices[item["arm"]])
    require(len({item["client"] for item in summaries}) == 1, "different final clients")
    return summaries
