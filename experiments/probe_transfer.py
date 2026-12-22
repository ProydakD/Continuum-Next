"""Влияние проверенной истории на выбор одного действия: 32 изолированные ветви."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import tempfile

from continuum_next import Store
from continuum_next.planning import recommend

HYPOTHESES = ["a0", "a1", "b0", "b1"]
BINDING = dict(version="v1", conditions="lab")


def plan(key, axis):
    if axis == "axis":
        groups = {"a": {"a0", "a1"}, "b": {"b0", "b1"}}
    else:
        groups = {"zero": {axis + "0"}, "one": {axis + "1"},
                  "other": {h for h in HYPOTHESES if h[0] != axis}}
    outcomes = [dict(id=name, excludes=[h for h in HYPOTHESES if h not in keep])
                for name, keep in groups.items()]
    return dict(kind="experiment", id=key, text=axis, hypotheses=HYPOTHESES,
                seconds=5 if axis == "axis" else 1, cost=0, risk=0, outcomes=outcomes, **BINDING)


def observe(probe, value, stamp):
    proof = dict(kind="evidence", id="e-" + stamp, claim="meter", source=probe["text"],
                 version=stamp, conditions="lab", text="observed", stance="supports")
    trial = dict(kind="attempt", id="t-" + stamp, source=proof["source"], evidence_id=proof["id"],
                 status="observed", experiment=probe["id"], text=probe["text"], result=value, outcome=value,
                 hypotheses=HYPOTHESES, retry_when="revision changed", seconds=probe["seconds"], cost=0, **BINDING)
    return [proof, trial]


def publish(store, key, entries):
    revision = store.get_task(key)["revision"]
    store.claim_task(key, expected_revision=revision)
    store.checkpoint_task(key, "compare", "saved", expected_revision=revision + 1, entries=entries)


def states(store, key, axis):
    yield "empty"
    publish(store, key, observe(plan("old", "axis"), axis, "first"))
    yield "history"
    change = dict(version="second", conditions="lab", reason="contract changed")
    report = store.impact("axis", **change)
    assert report["affected_tasks"] == 1
    store.impact("axis", confirm=report["digest"], **change)
    yield "stale"
    publish(store, key, observe(plan("old", "axis"), axis, "second"))
    yield "renewed"


def trial(store, key, truth):
    packet = store.handoff(key)
    result = recommend(packet, max_seconds=1, **BINDING)
    probe, = [p for p in packet["experiments"] if p["id"] == result["recommended"]]
    assert probe["seconds"] == 1
    value, = [o["id"] for o in probe["outcomes"] if truth not in o["excludes"]]
    publish(store, key, observe(probe, value, "current"))
    remaining = recommend(store.handoff(key), **BINDING)["remaining_hypotheses"]
    assert truth in remaining
    return len(remaining) == 1


def evaluate(root):
    total, solved = Counter(), Counter()
    for order in ("ab", "ba"):
        for axis in "ab":
            store = Store(root / f"{order}-{axis}.db", actor="historian", strict=True)
            key = store.create_task("sensor", "mode", "read", version="v1")["id"]
            entries = [dict(kind="claim", id=h, text=h) for h in HYPOTHESES + ["meter"]]
            publish(store, key, entries + [plan("first", order[0]), plan("last", order[1]), plan("old", "axis")])
            for state in states(store, key, axis):
                before = store.audit()
                for suffix in "01":
                    copy = store.backup(root / f"{order}-{axis}-{state}-{suffix}.db")
                    branch = Store(copy, actor="reader", strict=True, create=False)
                    assert branch.audit() == before
                    solved[state] += trial(branch, key, axis + suffix)
                    total[state] += 1
                assert store.audit() == before
    return dict(total=total, single_correct=solved)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(evaluate(Path(work)), sort_keys=True))
