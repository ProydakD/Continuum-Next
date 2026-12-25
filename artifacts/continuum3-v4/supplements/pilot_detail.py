"""Квитанции, цены и пропуски II. Офлайн. Ответы не генерируются."""
import csv
from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import sys


def load(path):
    return json.loads(path.read_bytes())


def check(test, why):
    if not test:
        raise ValueError(why)


def emit(path, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def interval(values):
    return {"minimum": min(values), "maximum": max(values), "median": median(values)}


def analyze(root, audit):
    work = root / "pilot"
    plan = load(work / "plan.json")
    score = load(audit / "pilot.json")
    slots, grouped, pair, assignments = [], defaultdict(list), {}, []
    for row in score["rows"]:
        grouped[row["slot_id"]].append(row)
        key = (row["project"], row["mirror"], row["branch"])
        check(key not in pair, "duplicate interpretation")
        pair[key] = row["slot_id"]
        assignments.append({field: row[field] for field in (
            "series", "project", "task", "step", "mirror", "group", "domain", "branch", "slot_id",
            "sha256", "proposal", "outcome", "technical_missing", "valid", "executed", "cost", "solved")})
    for i, item in enumerate(plan["slots"]):
        sid = item["slot_id"]
        fact = grouped[sid][0]
        record = score["costs"][sid]
        source = load(work / "receipts" / (item["sha256"] + ".json"))
        check(source["slot"] == sid and source["response_id"] == record["response_id"], "response mismatch")
        check(all(f["proposal"] == fact["proposal"] for f in grouped[sid]), "different choices on reuse")
        incoming, cached, outgoing = (record[k] for k in ("input_tokens", "cached_tokens", "output_tokens"))
        amount = Decimal(750 * (incoming - cached) + 75 * cached + 4500 * outgoing) / 10**9
        check(abs(amount - Decimal(str(record["usd"]))) < Decimal("1e-12"), "unexpected charge")
        slots.append(dict(order=i + 1, project=fact["project"], group=fact["group"], branch=fact["branch"],
                          domain=fact["domain"], slot_id=sid, evals=len(grouped[sid]), status=source["status"],
                          output_present=bool(source["output"]), prompt_bytes=item["prompt_bytes"],
                          prompt_tokens=item["prompt_tokens"], input_tokens=incoming,
                          input_minus_prompt=incoming - item["prompt_tokens"], cached_tokens=cached,
                          output_tokens=outgoing, reasoning_tokens=record["reasoning_tokens"],
                          cap_reached=outgoing == plan["config"]["max_output_tokens"],
                          elapsed_ns=record["elapsed_ns"], usd=amount))
    indexes = {s["slot_id"]: s for s in slots}
    check(len(indexes) == len(slots) == 200 and len(pair) == 260, "wrong final coverage")
    resources = load(work / "resources.json")
    memory = [event for project in resources.values() for event in project]
    distances, journal_equal, raw_equal = defaultdict(list), 0, 0
    for extra in plan["local_assignments"]:
        project, m = extra["project"], extra["mirror"]
        full, noise = (indexes[pair[project, m, mode]] for mode in ("FULL", "NOISE"))
        first = work / "requests" / (full["slot_id"][3:] + ".json")
        second = work / "local" / (extra["sha256"] + ".json")
        check(sha256(second.read_bytes()).hexdigest() == extra["sha256"], "local form changed")
        if extra["branch"] == "JOURNAL_RULE":
            journal_equal += int(first.read_bytes() == second.read_bytes())
            for key in ("prompt_bytes", "prompt_tokens", "input_tokens"):
                distances[key].append(full[key] - noise[key])
            if not m:
                reflected = indexes[pair[project, 1, "FULL"]]
                for key in ("prompt_bytes", "prompt_tokens", "input_tokens"):
                    distances["mirror_" + key].append(full[key] - reflected[key])
        else:
            raw_equal += int(first.read_bytes() == second.read_bytes())
    summary = dict(physical_calls=len(slots), assignments=len(pair), journal_rule_equal=journal_equal,
                   store_raw_equal=raw_equal, three_memory_builds_per_project=len(memory),
                   differences={k: interval(v) for k, v in distances.items()},
                   storage={k: interval([m[k] for m in memory]) for k in memory[0]},
                   accounting=interval([row["input_minus_prompt"] for row in slots]),
                   usd=sum(v["usd"] for v in slots), status_by_cap={}, order_blocks=[], cost_by_group={})
    for status in ("completed", "incomplete"):
        matching = [r for r in slots if r["status"] == status]
        summary["status_by_cap"][status] = {
            "slots": len(matching), "at_cap": sum(r["cap_reached"] for r in matching),
            "present": sum(r["output_present"] for r in matching),
            "usd": sum(v["usd"] for v in matching),
            "output_tokens": interval([r["output_tokens"] for r in matching]) if matching else None}
    for lo in range(0, len(slots), 50):
        frame = slots[lo:lo+50]
        summary["order_blocks"].append(dict(start=lo+1, stop=lo+len(frame),
            statuses=Counter(r["status"] for r in frame), branches=Counter(r["branch"] for r in frame),
            groups=Counter(r["group"] for r in frame)))
    for g in ("A", "B"):
        summary["cost_by_group"][g] = {}
        for branch in ("H0", "TXT", "ONE", "FULL", "NOISE"):
            subset = [v for v in slots if v["branch"] == branch and v["group"] == g]
            summary["cost_by_group"][g][branch] = {
                "slots": len(subset), "usd": sum(r["usd"] for r in subset),
                "median_elapsed_ns": median(v["elapsed_ns"] for v in subset),
                "outcomes": Counter(v["status"] for v in subset)}
    return slots, assignments, summary


if __name__ == "__main__":
    physical, evaluations, report = analyze(Path(sys.argv[1]), Path(sys.argv[2]))
    out = Path(sys.argv[3])
    out.mkdir(exist_ok=False)
    emit(out / "calls.csv", physical)
    emit(out / "evaluations.csv", evaluations)
    (out / "diagnostics.json").write_bytes((json.dumps(report, sort_keys=True, indent=2, default=str) + "\n").encode())
    print(len(physical), "unique calls;", len(evaluations), "assigned worlds;", report["usd"], "USD")
