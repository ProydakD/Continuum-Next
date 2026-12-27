import json
from pathlib import Path
from runpy import run_path

kit = run_path(str(Path(__file__).parents[1] / "111/run.py"))
session, history, states = (kit[k] for k in ("session", "history", "states"))


def sweep(packet, run):
    timeline = history(packet, run)
    return [run("task-diff", packet["task"]["id"], "--from", r, "--to", max(timeline))
            for r, snapshot in timeline.items() if states(snapshot) == packet["before"]]


def stable(rows):
    return {key for key, value in rows[0].items() if all(row[key] == value for row in rows)}


if __name__ == "__main__":
    with session("export") as a, session("export") as b:
        learned = stable(sweep(*a)) & stable(sweep(*b))
    with session("clock") as c:
        rows = sweep(*c)
        keep = learned & stable(rows)
        print(json.dumps(dict(matches=len(rows), variable=sorted(set(rows[0]) - stable(rows)),
                              removed=sorted(learned - keep), sections=sorted(keep),
                              sizes={k: len(rows[0][k]) for k in ("claims", "evidence") if k in keep})))
