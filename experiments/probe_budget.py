"""Одна проба, разные цели. Контрпример к универсальности отношения выигрыша к цене."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile

from continuum_next import Store
from continuum_next.planning import recommend


def panel(size):
    hypotheses = [f"h{i}" for i in range(size)]
    records = [dict(kind="claim", id=h, text=h) for h in hypotheses]
    for key, seconds, groups in (("binary", 1, 2), ("exact", 3, size)):
        outcomes = [dict(id=f"r{i}", excludes=[h for j, h in enumerate(hypotheses) if j % groups != i])
                    for i in range(groups)]
        records.append(dict(kind="experiment", id=key, text=key, hypotheses=hypotheses,
                            cost=0, risk=0, seconds=seconds, outcomes=outcomes,
                            version="v1", conditions="lab"))
    return records


def residual(plan, truth):
    # Для этой панели классы не пересекаются: ровно один возможный исход.
    outcome, = [o for o in plan["outcomes"] if truth not in o["excludes"]]
    return len(set(plan["hypotheses"]) - set(outcome["excludes"]))


def evaluate(store):
    rows = []
    for n in range(4, 17):
        key = store.create_task(f"sensor {n}", "find one mode", "compare", version="v1")["id"]
        store.claim_task(key, expected_revision=1)
        store.checkpoint_task(key, "read", "given", entries=panel(n), expected_revision=2)
        packet = store.handoff(key)
        result = recommend(packet, version="v1", conditions="lab", max_seconds=3)
        plans = result["ranked"]
        truths = result["remaining_hypotheses"]
        assert len(truths) == n and len(plans) == 2
        oracle = min(plans, key=lambda p: max(residual(p, h) for h in truths))
        single = recommend(packet, version="v1", conditions="lab", max_seconds=3, objective="one_probe")
        assert single["recommended"] == oracle["id"]
        assert single["ranked"][0]["worst_remaining"] == max(residual(oracle, h) for h in truths)
        for mode, choice in (("score", plans[0]), ("minimax", single["ranked"][0])):
            sizes = [residual(choice, h) for h in truths]
            rows.append(dict(size=n, mode=mode, chosen=choice["id"], worst=max(sizes),
                             seconds=choice["seconds"] * n, solved=sizes.count(1)))
    return {mode: {k: sum(row[k] for row in rows if row["mode"] == mode)
                   for k in ("solved", "size", "seconds")} for mode in ("score", "minimax")}


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(evaluate(Store(Path(work) / "panel.db")), sort_keys=True))
