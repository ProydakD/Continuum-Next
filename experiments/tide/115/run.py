import json
from pathlib import Path
from runpy import run_path

kit = run_path(str(Path(__file__).parents[1] / "111/run.py"))
session, history, states = (kit[k] for k in ("session", "history", "states"))


def trim(run, task):
    timeline = history(run("show", task), run)

    def changes(i, j):
        left, right = states(timeline[i]), states(timeline[j])
        return {k: (v, right[k]) for k, v in left.items() if right[k] != v}

    end = max(timeline)
    objective = changes(3, end)
    if not objective:
        return {"changed": 0}
    size, i, j = min((j-i, i, j) for i in range(3, end) for j in range(i+1, end+1)
                     if changes(i, j) == objective)
    diff = run("task-diff", task, "--from", i, "--to", j)
    return dict(changed=len(objective), evidence=len(diff["evidence"]), original=end-3,
                clip=[i, j], saved=end-3-size, last=changes(end-1, end) == objective)


if __name__ == "__main__":
    results = {}
    for name in ("clock", "export", "impact"):
        with session(name) as (p, run):
            if name == "impact":
                results[name] = trim(run, p["task_id"])
                results["control"] = trim(run, p["control_id"])
            else:
                results[name] = trim(run, p["task"]["id"])
    print(json.dumps(results))
