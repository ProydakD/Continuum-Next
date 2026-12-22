"""Дополнительный пересчёт координатора. Использует функции V1/V2, не запускает агент или модель."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
sys.path[:0] = [str(HERE / n) for n in ("V1", "V2")]
import recount as v1
import verify as v2

from replay import encode, read, sha


def equal(left, right):
    if encode(left) != encode(right):
        raise ValueError(f"mismatch: {str(left)[:200]} vs {str(right)[:200]}")


def included(actual, expected):
    equal(dict(actual), {k: expected.get(k, 0) for k in actual})


def check_blocks(rows, spec, published):
    counts, decisions = defaultdict(Counter), defaultdict(dict)
    for row in rows:
        mode, variant, steps = row["policy"], row["variant"], row["steps"]
        group = str(row["budget"]) if variant == "main" else variant
        args = json.loads(steps[0]["request"])
        p, history = args["packet"], args["history"]
        equal((p["budget"], row["draw"]), (row["budget"], spec["draw"]))
        f, r = divmod(row["i"], 2)
        if variant in ("paired", "axis_change", "restore_axis", "reverse"):
            f = 1 - f
        if variant in ("new_rate", "reverse") or (variant in ("reissue", "restore_reissue")
                                                  and not spec["same_number"]):
            r = 1 - r
        truth = p["fields"][f], p["rates"][r]
        outcome = v1.numeric(p, truth, steps)
        if variant == "main" and mode == "relevant":
            axis = v2.first_bit(p, history)
            first = steps[0]["proposal"]["probe_id"]
            equal(first, axis)
        reopened = mode == "repeat" or variant.startswith("restore_")
        cost = sum(len(h["rows"]) for h in history)
        prior, restoration = (2, cost) if reopened else (cost, 0)
        counts[mode, group].update(n=1, initial=1, calibration=1, prior=prior, restoration=restoration,
                                   meters=2+prior+restoration+outcome["probes"], plan_error=0, skip=0, **outcome)
        decisions[mode][f"{group}:{row['i']}"] = [(step["request"], step["proposal"]) for step in steps]
    equal(sorted(counts), sorted((k, g) for k in published for g in published[k]))
    for (mode, group), values in counts.items():
        included(values, published[mode][group])
    equal(decisions["p2"], decisions["relevant"])
    return Counter(block_records=len(rows), same_p2=len(decisions["p2"]),
                   one_bit=8, probes=sum(v["probes"] for v in counts.values()))


def check_history(spec, data, published):
    count = Counter()
    groups = []
    queries = spec["questions"]

    def check(q, row, pairs, selected, stats):
        added, renewed = v2.check_history_row(q, row, pairs, selected, stats)
        for node, source in zip(row["nodes"], q["nodes"], strict=True):
            if source["selector"]:
                count["selectors"] += 1
            else:
                truth = source["truth"]
                verdict = v1.numeric(source["packet"], (truth["field"], truth["rate"]), node["steps"])
                equal([verdict["solved"], verdict["wrong"]], [node["solved"], False])
                count["numeric"] += 1
        count["four_operands"] += int(len(q["nodes"]) == 4)
        count["tasks"] += 1
        return added, renewed

    def compare(stats, record):
        included({k: stats[k] for k in ("solved", "tasks", "refusals", "errors", "meters", "initial",
                                  "probes", "calibration", "restoration")}, record)
        equal(stats["worker_calls"], record["calls"])

    common = Counter()
    for q, row in zip(queries[:24], data["common"], strict=True):
        groups.append(check(q, row, [], False, common)[0])
    compare(common, published["common"])
    windows = dict(H0=[], H4=groups[-4:], H12=groups[-12:], H24=groups, first12=groups[:12],
                   irrelevant=[[v2.fixed(n) for n in batch] for batch in spec["unrelated"]])
    shares = {name: [pair for cluster in batches for pair in cluster] for name, batches in windows.items()}
    for name, refs in shares.items():
        equal(refs, v2.snapshot_pairs(data["snapshots"][name]))
    for name, seq in data["shared"].items():
        pairs = shares.get(name, shares["H0" if name == "H0_plan" else "H24"])
        selected = name in ("ideal", "H24_static", "H24_exec", "H24_plan")
        stats = Counter()
        for q, row in zip(queries[24:], seq, strict=True):
            check(q, row, pairs, selected, stats)
        compare(stats, published["shared"][name])
    for name, seq in data["own"].items():
        pairs = []
        track = name not in ("none", "no_history", "all_off")
        selected = name in ("static", "exec", "plan", "no_choice", "no_exec")
        stats = Counter()
        for q, row in zip(queries, seq, strict=True):
            added, renewed = check(q, row, pairs, selected, stats)
            if track:
                equal(v2.snapshot_pairs(row["journal"]), added)
                pairs = [h for h in pairs if v2.source(h) not in renewed] + added
            else:
                equal(row["journal"], None)
        compare(stats, published["own"][name])
    for kind, a, alternatives in [("own", "plan", ("note", "static", "exec", "no_exec")),
                                  ("own", "none", ("no_history", "all_off")),
                                  ("shared", "H24", ("H24_note", "H24_plan", "H24_static", "H24_exec", "ideal")),
                                  ("shared", "H0", ("irrelevant", "H0_plan"))]:
        for b in alternatives:
            equal(v2.decisions(data[kind][a]), v2.decisions(data[kind][b]))
    equal(count["tasks"], 448)
    return count


def main(name):
    if name not in ("open", "selection", "final") or not __debug__:
        raise ValueError("use a registered, completed series and no -O")
    root = BASE / name
    pin = read(root / "pin.json")["plan"]
    plan = read(root / "plan.json")
    inputs = read(root / "inputs.json.gz")
    report = read(root / "result.json")
    equal((pin, plan["split"], sha(encode(inputs))), (sha(encode(plan)), name, plan["input_hash"]))
    equal((len(inputs), report["pin"]), (24 if name == "final" else 8, pin))
    counts = Counter()
    for i, (spec, unit) in enumerate(zip(inputs, report["units"], strict=True)):
        def data(stage):
            path = root / "records" / f"{stage}-{i:02}.json.gz"
            equal(sha(path.read_bytes()), unit["metrics"][stage]["sha256"])
            row = read(path)
            check = row.pop("checksum")
            equal((row["pin"], row["stage"], row["index"], check), (pin, stage, i, sha(encode(row))))
            return row["data"]

        counts.update(check_blocks(data("block"), spec["block"], unit["block"]))
        equal(v1.count_readers(data("reader"), spec["reader"]), unit["reader"])
        counts.update(reader_actions=6)
        counts.update(check_history(spec["history"], data("history"), unit["history"]))
    result = dict(pin=pin, sha256=sha256((root / "result.json").read_bytes()).hexdigest(), checked=counts)
    target = HERE / f"recount-{name}.json"
    if not target.exists():
        v1.save(target, result)
    equal(read(target), result)
    print(encode(result).decode())


if __name__ == "__main__":
    main(sys.argv[1])
