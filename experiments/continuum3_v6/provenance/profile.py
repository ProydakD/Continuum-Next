"""Разведочные разрезы check. Не участвуют в выборе BASE_I."""
from collections import Counter
import json
from statistics import median

from .aggregate import lines, totals


def profile(folder, base):
    scores = list(lines(folder / "scores.jsonl"))
    times = list(lines(folder / "times.jsonl"))
    events = list(lines(folder / "events.jsonl"))
    public = {r["case"]: r["visible"] for r in lines(folder / "public.jsonl")}
    panels = {}
    for p in ("main", "guard"):
        panel = [r for r in scores if r["panel"] == p]
        arms = {}
        for arm in ("TRACE", base, "SQL", "NO_LINK"):
            selected = [r for r in panel if r["arm"] == arm]
            costs = [r["search_ns"] for r in times if r.get("arm") == arm and r["panel"] == p]
            plans = [e["plan"] for e in events if e["phase"] == "choice" and e["panel"] == p
                     and e["arm"] == arm and e["plan"]["action"] is None]
            blocked = sum(q["proposal"] is not None and q["decision"] is None for q in plans)
            known = sum(sum(len(run["groups"]) == 1 for run in public[row["case"]]["runs"])
                        for row in selected)
            disputed = sum(len(public[row["case"]]["runs"]) for row in selected) - known
            counts = totals(selected)["attribution"]
            arms[arm] = dict(search_total_ns=sum(costs), search_median_ns=median(costs),
                             search_calls=len(costs), proposals_blocked=blocked,
                             unknown_initial=disputed, resolved=counts["groups_claimed"]-known,
                             resolved_correct=counts["groups_correct"]-known,
                             strata={k: totals([r for r in selected if k in r["cell"].split(":")])
                                     for k in ("release", "parity", "registry", "unknown", "2", "3")})
        panels[p] = arms
    by_case = {r["case"]: r for r in scores if r["arm"] == "TRACE"}
    trees = Counter()
    for r in by_case.values():
        for key in ("nodes", "leaves", "worlds", "best_uniform_count"):
            trees[key] += r["tree"][key]
    elapsed = json.loads((folder/"complete.json").read_bytes())["wall_ns"]
    return dict(panels=panels, exact_trees=trees,
                wall_ns_per_project=elapsed/len({r["project"] for r in scores}))
