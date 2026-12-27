"""Прямое наблюдение за выбором метода вместо решения о применимости."""
from itertools import product
import json
from pathlib import Path
import sys

from continuum_next.planning import recommend
from experiments.tide.reversals import reversals

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))
from test_270_planning import TARGET, choose, measurement, packet, plan, policy


def outcome(support_a, cheap_a, risky_a, rank, *, donor):
    task = packet(designs=[
        plan("a", cost=1 if cheap_a else 2, risk=5 if risky_a else 1),
        plan("b", cost=2 if cheap_a else 1, risk=1 if risky_a else 5),
    ])
    if rank:
        evidence = [measurement("a" if support_a else "b", "1")] if donor else []
        mapping = policy("past")
        for field in ("bindings", "confirmations"):
            mapping[field] = [r for r in mapping[field] if r["experiment"] != "read-c"]
        report = choose(task, packet("past", *evidence), policy=mapping)
    else:
        report = recommend(task, objective="score", **TARGET)
    assert report["recommended"] in ("read-a", "read-b")
    return report["recommended"] == "read-a"


def observations(donor):
    rows = []
    for bits in product([False, True], repeat=4):
        factors = dict(zip(("support_a", "cheap_a", "risky_a", "rank"), bits))
        rows.append(dict(session="A" if bits[0] else "B",
                         factors=factors, outcome=outcome(**factors, donor=donor)))
    return rows


if __name__ == "__main__":
    rows = observations(True)
    examples = reversals(rows)
    checked = 0
    for card in examples:
        for record in card["gain"] + card["loss"]:
            assert outcome(**record["factors"], donor=True) == record["outcome"]
            checked += 1
    print(json.dumps(dict(cards=examples, checked=checked, no_donor=reversals(observations(False)),
                          rows=rows)))
