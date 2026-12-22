"""Стоимость только фактически прошедших операций, без оценки токенов по символам."""
from collections import Counter

from .reader import size, snapshot


def _cost(row):
    results = Counter(tasks=1, solved=int(row["solved"]), correct=int(row["correct"]),
                      refusals=int(row["refusal"]), errors=int(bool(row["errors"])),
                      ns=row["ns"], runtime_ns=row["runtime_ns"], worker_ns=0,
                      input_bytes=size(row["notice"]), output_bytes=0, probes=0, initial=0, restoration=0,
                      calibration=0, dangerous=0, wrong_reference=0, journal_ns=0, journal_bytes=0,
                      journal_events=0, inferences=0, evaluations=0, executions=0,
                      repeated=0, reused=0, compiled=0, calls=0, skipped=0, scanned=0,
                      accepted_dangerous=0, invalid_plans=0, projection_bytes=0)
    if row["journal"]:
        delta = row["journal"]
        results.update(journal_ns=delta["write_ns"], journal_events=len(delta["receipt"]["events"]),
                       journal_bytes=size(delta["receipt"]["events"]))
    for node in row["nodes"]:
        projection = node["projection"]
        results.update({k: int(node[k]) for k in ("initial", "probes", "restoration", "calibration",
                                                "dangerous", "wrong_reference")})
        results.update(scanned=projection["scanned"], projection_bytes=projection["bytes"],
                       compiled=projection["compiled"],
                       invalid_plans=int(not node["valid_plan"]),
                       skipped=int(node.get("assessment", {}).get("service_skip", False)),
                       accepted_dangerous=int(node.get("assessment", {}).get("post", {}).get("dangerous", False)),
                       executions=2 if "expr" in node else 0)
        if "discovery" in node:
            results.update(reused=int(not node["initial"] and node["solved"]),
                           input_bytes=len(node["request"]["wire"].encode()),
                           output_bytes=len(node["commitment"]["wire"].encode()))
        for reading in (node["fresh"], node.get("discovery")):
            if reading:
                results.update(input_bytes=len(reading["request"]["wire"].encode()),
                               output_bytes=size(reading["pair"]))
        for step in node["steps"]:
            cost = step["cost"]
            results.update({k: cost[k] for k in ("input_bytes", "output_bytes", "inferences", "evaluations")})
            results.update(worker_ns=cost["ns"], calls=1)
    if any("expr" in n for n in row["nodes"]) and all(n["solved"] for n in row["nodes"]):
        results.update(executions=1)
    results["meters"] = sum(results[k] for k in ("initial", "probes", "restoration", "calibration"))
    return results


def _total(rows, *, cumulative=False):
    totals, curve, observed = Counter(), [], set()
    for row in rows:
        totals.update(_cost(row))
        for node in row["nodes"]:
            for pair in [node["fresh"] and node["fresh"]["pair"], node["acquired"]]:
                if pair:
                    scope = tuple(sorted(pair["scope"].items()))
                    totals["repeated"] += int(scope in observed)
                    observed.add(scope)
        if cumulative:
            curve.append({k: totals[k] for k in ("tasks", "meters", "initial", "probes", "restoration",
                                                "calibration", "solved", "correct", "errors", "refusals",
                                                "dangerous", "ns", "journal_bytes", "journal_ns",
                                                "input_bytes", "output_bytes", "repeated")})
    result = dict(totals, tokens=None, db_bytes=rows[-1]["journal"]["bytes"] if rows and rows[-1]["journal"] else 0)
    if cumulative:
        result["cumulative"] = curve
    return result


def break_even(branch, baseline, unit="meters", *, parity=True):
    """Первый шаг, с которого строгое преимущество сохраняется до конца."""
    first = None
    for current, reference in reversed(list(zip(branch, baseline, strict=True))):
        if current[unit] >= reference[unit]:
            break
        if parity and (current["solved"] < reference["solved"] or current["correct"] < reference["correct"]
                       or current["dangerous"] > reference["dangerous"] or current["errors"] > reference["errors"]):
            break
        first = current["tasks"]
    return first


def _paired(a, b):
    common = [(left, right) for left, right in zip(a, b, strict=True) if left["solved"] and right["solved"]]
    return dict(tasks=len(common), baseline=sum(_cost(left)["meters"] for left, _ in common),
                candidate=sum(_cost(right)["meters"] for _, right in common))


def summary(result):
    shared = {name: _total(rows) for name, rows in result["shared"].items()}
    for name, total in shared.items():
        delta = result["snapshots"][snapshot(name)]
        total.update(db_bytes=delta["bytes"], journal_ns=delta["write_ns"],
                     journal_bytes=size(delta["receipt"]["events"]),
                     journal_events=delta["receipt"]["audit"]["events"])
    own = {name: _total(rows, cumulative=True) for name, rows in result["own"].items()}
    baseline = own["none"]["cumulative"]
    for name, total in own.items():
        curve = total["cumulative"]
        total.update(break_even=break_even(curve, baseline),
                     meters_only_break_even=break_even(curve, baseline, parity=False),
                     wall_break_even=break_even(curve, baseline, "ns"),
                     paired=_paired(result["own"]["none"], result["own"][name]))
    return dict(seed=result["seed"], transfer=result["transfer"], planner=result["planner"],
                common=_total(result["common"]), irrelevant_meters=2 * sum(map(len, result["unrelated"])),
                shared=shared, own=own,
                paired={name: _paired(result["shared"]["H0_plan" if name.endswith("_plan") else "H0"], rows)
                        for name, rows in result["shared"].items()})
