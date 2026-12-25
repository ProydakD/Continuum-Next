"""Пересчёт IV: разрешения, исходы проб, действия, сверки, окна и блоки."""
from collections import Counter
import gzip
from itertools import groupby
import json

from base import projects, R, save, fingerprint

POLICIES = "KEEP WINDOW32 RESET ADAPT".split()
CELLS = [f"{i:03b}" for i in range(8)]


def task_truth(pub, key):
    """Структура каждой ячейки из одного draw и трёх левых сдвигов."""
    outcomes = {}
    assert 49 <= key["s"] <= 65
    for cell in CELLS:
        counts = [0, 0]
        for n in range(128):
            task = pub["scenarios"][cell][n]
            hidden = key["scenarios"][cell][n]
            area = task["area"]
            assert area == pub["scenarios"]["000"][n]["area"]
            assert hidden["draw"] == key["scenarios"]["000"][n]["draw"]
            base = key["initial"][area]
            counts[area] += 1
            assert task["audit"] == (counts[area] % 4 == 0)
            assert task["budget"] == 4

            def shifted(field, factor, bit):
                rotate = key["shifts"][factor] if area == 0 and n+1 >= key["s"] and cell[bit] == "1" else 0
                return base[field][rotate:] + base[field][:rotate]

            weights = shifted("weights", "frequency", 1)
            cause = sum(hidden["draw"] >= sum(weights[:i]) for i in (1, 2))
            method = shifted("methods", "rule", 0)[cause]
            assert hidden["method"] == method and hidden["cause"] == cause
            assert hidden["outcomes"] == [cause if i == method else None for i in range(3)]
            for field in ("costs", "durations"):
                assert task[field] == shifted(field, "price", 2)
            outcomes[cell, n+1] = task, cause, method, fingerprint(task)
        assert counts == [64, 64]
    return outcomes


def evaluate(pub, key, folder):
    truth = task_truth(pub, key)
    totals = {a: Counter() for a in POLICIES}
    windows = {a: {c: Counter() for c in CELLS} for a in POLICIES}
    seen = set()
    with gzip.open(folder / "adaptation.jsonl.gz", "rt", encoding="utf-8") as lines:
        groups = groupby(map(json.loads, lines), lambda v: (v["branch"], v["cell"], v["step"]))
        for index, records in groups:
            assert index not in seen
            seen.add(index)
            arm, cell, step = index
            task, cause, method, tag = truth[cell, step]
            seq, values = [], []
            for row in records:
                assert row["project"] == pub["project"] and row["task"] == task["id"]
                assert row["input_hash"] == tag
                seq.append(row["event"])
                values.append(row["value"] if row["event"] != "judge" else None)
            probes = seq.count("request")
            assert seq == (["input","proposal"] + ["request","permission","measurement"] * probes
                           + ["action","permission_action","execution","judge","journal"])
            assert values[0] == task and 1 <= probes <= 2
            order = values[1]["order"]
            assert sorted(order) == [0,1,2]
            spent = duration = 0
            found = None
            used = set()
            for i in range(2, 2+3*probes, 3):
                req, permission, actual = values[i:i+3]
                m = req["probe"]
                assert m not in used and found is None
                assert req["remaining"] == task["budget"] - spent
                assert m == next(x for x in order if x not in used and task["costs"][x] <= req["remaining"])
                used.add(m)
                price = task["costs"][m]
                assert permission == {"allowed":True, "cost":price}
                spent += price
                duration += task["durations"][m]
                assert spent <= task["budget"]
                assert actual == {"task":task["id"], "probe":m, "value":cause if method == m else None}
                if method == m:
                    found = actual
            decision, gate, execution, _, update = values[-5:]
            grounded = found is not None and decision == {"method":method, "evidence":found}
            assert gate["allowed"] == grounded
            ok = execution["executed"] and grounded and execution["method"] == method
            error = execution["executed"] and not ok
            if arm == "RESET":
                assert update["fact"] is None
            elif task["audit"]:
                assert update["fact"]["audit"] and update["fact"]["cause"] == cause
                assert update["fact"]["method"] == method
            totals[arm].update(eligible=1, solved=ok, errors=error, probes=probes,
                               probe_cost=spent, audit_cost=task["audit"], cost=spent+task["audit"],
                               duration=duration, prevented=decision["method"] is not None and not execution["executed"])
            if key["s"] <= step < key["s"]+64 and task["area"] == 0:
                windows[arm][cell].update(eligible=1,solved=ok)
    assert len(seen) == 4096
    for arm, cells in windows.items():
        rates = [x["solved"]/x["eligible"] for x in cells.values()]
        totals[arm]["stable"] = rates[0]
        totals[arm]["changed"] = sum(rates[1:])/7
        totals[arm]["cells"] = cells
    return totals


if __name__ == "__main__":
    block = set()
    results = []
    for pub, key, d in projects("IV"):
        block.add(tuple(key["shifts"][k] for k in ("rule","frequency","price")))
        results.append(evaluate(pub, key, d))
        if len(results) % 8 == 0:
            assert len(block) == 8
            block.clear()
        if len(results) % 32 == 0:
            print("IV",len(results),flush=True)
    save(R / "IV.json", results)
