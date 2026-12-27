import json
from pathlib import Path
from runpy import run_path

kit = run_path(str(Path(__file__).parents[1] / "111/run.py"))
session, history, states = (kit[k] for k in ("session", "history", "states"))


def projection(old, new, key):
    prior = {e["id"]: e for e in old["evidence"]}
    direct = {e["claim"] for e in new["evidence"]
              if e["id"] not in prior or prior[e["id"]].get(key) != e.get(key)}
    return direct, direct | {c["id"] for c in new["claims"] if direct.intersection(c["requires"])}


def learn():
    candidates = []
    for name in ("clock", "export"):
        with session(name) as (p, run):
            old = run("show", p["task"]["id"], "--at", 3)
            actual = {k for k, v in states(p).items() if states(old)[k] != v}
            fields = set().union(*(row.keys() for row in p["evidence"]))
            candidates.append({key for key in fields if projection(old, p, key)[1] == actual})
    return sorted(set.intersection(*candidates))


if __name__ == "__main__":
    measure = run_path(str(Path(__file__).parents[1] / "113/run.py"))["measure"]
    keys = learn()
    results = {}
    with session("impact") as (p, run):
        for role in ("task_id", "control_id"):
            old, new = run("show", p[role], "--at", 3), run("show", p[role])
            results[role] = dict(full=measure(old, new), lenses={
                k: list(map(sorted, projection(old, new, k))) for k in keys})
    print(json.dumps(results))
