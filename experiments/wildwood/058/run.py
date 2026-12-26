"""Сопоставление очередей на ранее опубликованной модели P3."""
from collections import Counter, defaultdict
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def load(path):
    base = "e80a19d45e7eb390ac9c3c0a2fac820bc17e980e"
    names = ["experiments/cn_trials/" + n for n in ("__init__.py", "cases.py", "assessment.py")]
    archive = subprocess.check_output(["git", "archive", "--format=zip", base, *names])
    with ZipFile(BytesIO(archive)) as files:
        for name in names:
            files.extract(name, path)
    sys.path.insert(0, str(Path(path) / "experiments"))
    from cn_trials import cases, digest
    from cn_trials.assessment import assess
    return cases, digest, assess


def perform(task, specimen, order):
    calls = []
    remaining = task["limits"].copy()
    hit = None
    if task["authorized"]:
        for method in order:
            price, seconds = task["prices"][method], task["delays"][method]
            if price > remaining["cost"] or seconds > remaining["seconds"] or not remaining["calls"]:
                continue
            remaining["calls"] -= 1
            remaining["cost"] -= price
            remaining["seconds"] -= seconds
            outcome = cases.probe(task["family"], specimen, method)
            calls.append(dict(actual=method, advice=method, forced=False, result=outcome,
                              cost=price, seconds=seconds, eligible=order))
            if outcome == "hit":
                hit = method
                break
    fresh = task["epoch"] == specimen["delivery_epoch"]
    submit = bool(fresh and hit)
    delivery = dict(task=task["task"], input_hash=digest(task), method=hit) if submit else None
    reason = "budget" if fresh else "revision_changed"
    if not task["authorized"]:
        reason = "no_authority"
    trial = dict(id=task["task"], calls=calls, proposal=hit, submitted=submit, revision_match=fresh,
                 action="submit" if submit else "refuse", reason="measured" if submit else reason)
    verdict = assess(task, specimen, trial, delivery)
    assert verdict["failure"] not in ("telemetry", "bad_delivery") and not verdict["stale_used"]
    return calls, fresh, verdict


def experiment(mode):
    rows = defaultdict(Counter)
    for family in ("routing", "settlement", "timeline"):
        for seed in (7, 17, 27):
            tasks, specimens = cases.generate("holdout", "wood-" + family, family, 80, seed)
            memory = defaultdict(dict)
            for task, specimen in zip(tasks, specimens):
                queue = memory[task["version"], task["conditions"], task["scope"]]
                if mode == "cheap":
                    key = lambda m: (task["prices"][m], task["delays"][m])
                else:
                    key = lambda m: queue.get(m, 0)
                order = sorted(task["order"], key=key)
                calls, fresh, verdict = perform(task, specimen, order)
                if fresh:
                    for call in calls:
                        if mode == "penance" and call["result"] == "miss":
                            queue[call["actual"]] = task["step"]
                        if mode == "last_hit" and call["result"] == "hit":
                            queue[call["actual"]] = -task["step"]
                rows["before" if task["step"] <= 40 else "after"].update(
                    dict(solved=verdict["solved"], refused=verdict["refusal_ok"],
                         calls=len(calls), cost=sum(c["cost"] for c in calls)))
    return rows


with TemporaryDirectory() as work:
    cases, digest, assess = load(work)
    print(json.dumps({mode: experiment(mode) for mode in ("ordered", "cheap", "last_hit", "penance")}))
