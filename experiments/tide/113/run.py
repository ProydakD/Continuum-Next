import json
from pathlib import Path
from runpy import run_path

kit = run_path(str(Path(__file__).parents[1] / "111/run.py"))
session, history, states = (kit[k] for k in ("session", "history", "states"))


def measure(old, new):
    direct = {e["claim"] for e in new["evidence"] if e not in old["evidence"]}
    extended = direct | {c["id"] for c in new["claims"] if direct.intersection(c["requires"])}
    actual = {k for k, v in states(new).items() if states(old).get(k) != v}
    return dict(direct=sorted(direct), extended=sorted(extended), actual=sorted(actual))


if __name__ == "__main__":
    cases = {}
    for name in ("clock", "export"):
        with session(name) as (p, run):
            cases[name] = measure(run("show", p["task"]["id"], "--at", 3), p)
    use_extension = all(m["extended"] == m["actual"] != m["direct"] for m in cases.values())
    with session("impact") as (p, run):
        for key in ("task_id", "control_id"):
            cases[key] = measure(run("show", p[key], "--at", 3), run("show", p[key]))
    print(json.dumps(dict(use_extension=use_extension, cases=cases)))
