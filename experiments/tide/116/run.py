import json
from pathlib import Path
from runpy import run_path

kit = run_path(str(Path(__file__).parents[1] / "111/run.py"))
session, history, states = (kit[k] for k in ("session", "history", "states"))
import tempfile

from continuum_next.store import Store


def lesson():
    trim = run_path(str(Path(__file__).parents[1] / "115/run.py"))["trim"]
    with session("clock") as (p, run):
        clock = trim(run, p["task"]["id"])
        seed = run("show", p["task"]["id"], "--at", 3)
        drift = p["evidence"][-1]
    with session("export") as (p, run):
        other = trim(run, p["task"]["id"])
    shapes = {(d["clip"][1]-d["clip"][0], d["changed"]) for d in (clock, other)}
    return seed, drift, shapes


def clone(row, prefix):
    item = {key: row[key] for key in ("kind", "text", "stance", "source") if key in row}
    for key in ("id", "claim"):
        if key in row:
            item[key] = prefix + row[key]
    if row.get("requires"):
        item["requires"] = [prefix + k for k in row["requires"]]
    return item


def compose(store, seed, drift, prefixes):
    task = store.create_task("Два стенда", "Сравнить задержки", "Измерить")["id"]
    store.claim_task(task, expected_revision=1)
    records = [clone(e, k) for k in prefixes for e in seed["claims"] + seed["evidence"]]
    store.checkpoint_task(task, "Сверить", "Замер", expected_revision=2, entries=records)
    for i, k in enumerate(prefixes):
        store.claim_task(task, expected_revision=3+2*i)
        store.checkpoint_task(task, "Разобраться", "Дрейф", expected_revision=4+2*i,
                              entries=[clone(drift, k)])
    return task


def trace(store, task):
    end = store.handoff(task)["task"]["revision"]
    return {i: states(store.handoff(task, revision=i)) for i in range(3, end+1)}


def delta(a, b):
    return {k: (v, b[k]) for k, v in a.items() if b[k] != v}


if __name__ == "__main__":
    seed, drift, shapes = lesson()
    with tempfile.TemporaryDirectory() as work:
        store = Store(Path(work) / "lab.db", actor="tester")
        rows = trace(store, compose(store, seed, drift, ["a", "b"]))
    goal = delta(rows[3], rows[max(rows)])
    pairs = {(i, j): delta(a, b) for i, a in rows.items() for j, b in rows.items() if j > i}
    single = min(j-i for (i, j), d in pairs.items() if d == goal)
    clips = {pair: d for pair, d in pairs.items() if (pair[1]-pair[0], len(d)) in shapes}
    output = {k: v for d in clips.values() for k, v in d.items()}
    print(json.dumps(dict(shapes=sorted(shapes), single=single, clips=list(clips), exact=output == goal,
                          changes=len(goal), cost=sum(j-i for i, j in clips))))
