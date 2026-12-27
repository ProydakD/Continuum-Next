"""Два черновика с одной исходной ревизией, без записи в базу."""
import json
import sys
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.task_diff import Snapshot, compare


def snap(values):
    return Snapshot(values, {}, {}, set(), None, {})


base = dict(id="t", workspace="lab", revision=1, head="a", updated_seq=1,
            status="active", result="-", next_step="-")
writes = list(product(("result", "next_step"), ("A", "B")))
rows = {}
for depends, compound in product((False, True), repeat=2):
    stale = paid = wrong = 0
    for (first, x), (second, y) in product(writes, repeat=2):
        live = dict(base, revision=2, head="b", updated_seq=2)
        live[first] = x
        proposal = dict(live)
        proposal[second] = y
        stale += live["revision"] != base["revision"]
        other = "next_step" if second == "result" else "result"
        if compound:
            live[other] = proposal[other] = "changed"
        if not compare(snap(live), snap(proposal), None, {})["changed_fields"]:
            paid += 1
            other = "next_step" if second == "result" else "result"
            wrong += live[second] != y or (depends and live[other] != base[other])
    rows[f"depends={depends} compound={compound}"] = dict(control=stale, reviews=stale-paid, incorrect=wrong)
print(json.dumps(rows))
