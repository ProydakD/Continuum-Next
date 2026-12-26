"""Двухревизионный разрыв на непрерывных непустых отрезках."""
from collections import Counter
import json
from pathlib import Path
import tempfile

from continuum_next import Store

keys = ["A", "B", "X"]


def proof(key, claim, env):
    return dict(kind="evidence", id=key, claim=claim, stance="supports", text="sample",
                source="ci/" + claim, conditions=env, version="100")


def publish(store, moves):
    task = store.create_task("History", "Compare", "Run", version="v1")["id"]
    store.claim_task(task, expected_revision=1)
    entries = [dict(kind="claim", id=k, text="unit", requires=["A"] if k == "B" else []) for k in keys]
    entries += [proof(name + env, name, env) for name in ("B", "X") for env in ("prod", "dev")]
    for i, bit in enumerate(moves):
        if i:
            entries = [dict(kind="withdraw", target=f"a{i-1}", reason="replace")]
        entries.append(proof(f"a{i}", "A", "prod" if bit else "dev"))
        store.checkpoint_task(task, "Run", "updated", expected_revision=i+2, release=False, entries=entries)
    return task


def join(one, two):
    a, b, fault = one
    c, d, other = two
    return a, d, fault or other or (b and c)


def summary(bits):
    record = (bits[0], bits[0], False)
    for bit in bits[1:]:
        record = join(record, (bit, bit, False))
    return record


def check(store, task, n, env):
    target = dict(version="v1", strict=True, conditions=env)
    truth, trace = [], []
    for rev in range(3, 3+n):
        step = store.select(task, keys, revision=rev, **target)
        truth.append(set(keys) - {row["id"] for row in step["included"]})
        if not trace:
            trace.append(truth[0].copy())
        else:
            report = store.task_diff(task, from_revision=rev-1, to_revision=rev,
                                     compare_applicability=True, **target)
            trace.append(trace[-1] ^ {r["id"] for r in report["applicability_changes"]})
    scores = Counter()
    for k in keys:
        for i in range(n):
            for j in range(i+2, n+1):
                bits = [k in t for t in trace[i:j]]
                gap = any(k in truth[p] and k in truth[p+1] for p in range(i, j-1))
                scores["windows"] += 1
                scores["gaps"] += gap
                scores["endpoint_errors"] += (bits[0] and bits[-1]) != gap
                scores["count_errors"] += (sum(bits) >= 2) != gap
                for cut in range(1, len(bits)):
                    left, right = summary(bits[:cut]), summary(bits[cut:])
                    scores["splits"] += 1
                    scores["ordered_errors"] += join(left, right)[2] != gap
                    scores["swapped_errors"] += join(right, left)[2] != gap
    return scores


with tempfile.TemporaryDirectory() as work:
    store = Store(Path(work) / "history.db", actor="historian")
    moves = [1, 0, 1, 0, 0, 1, 0, 1, 1, 0, 1]
    task = publish(store, moves)
    print(json.dumps({env: check(store, task, len(moves), env) for env in ("prod", "dev")}))
