"""Ставки за хвост очереди по отрицательным исходам публичных проб."""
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


def choose(task, history):
    base = task["order"]
    price = sorted(base, key=lambda m: (task["prices"][m], task["delays"][m]))
    n = min(4, *(len(history[m]) for m in base))
    rows = {m: history[m][-n:] if n else [] for m in base}
    votes = {m: sum(r == "miss" for _, r in rows[m]) for m in base}
    hits = {m: max((k for k, r in rows[m] if r == "hit"), default=0) for m in base}
    misses = {m: max((k for k, r in rows[m] if r == "miss"), default=0) for m in base}
    lose = max(base, key=votes.get)
    sale = [m for m in price if m != lose] + [lose] if votes[lose] else price
    return dict(ordered=base, cheap=price, auction=sale,
                last_hit=sorted(base, key=lambda m: -hits[m]), penance=sorted(base, key=misses.get)), n


def evaluate():
    stats = defaultdict(lambda: defaultdict(Counter))
    for family in ("routing", "settlement", "timeline", "gauge"):
        flat = family == "gauge"
        for seed in range(41, 49):
            series = "development" if flat else "holdout"
            tasks, specimens = cases.generate(series, "board-" + family, family, 80, seed)
            bank = defaultdict(lambda: defaultdict(list))
            prior = {}
            for task, specimen in zip(tasks, specimens):
                step = task["step"]
                # Берём лишь новую открытую квитанцию предыдущего шага, не его закрытый ответ.
                for k, method, result, issuer, source in task["shared"]:
                    if k == step - 1 and k in prior and issuer == "shared":
                        bank[prior[k]][method].append((k, result))
                key = (task["version"], task["conditions"], task["scope"])
                plans, n = choose(task, bank[key])
                group = "uniform" if flat else ("before" if step <= 40 else "after")
                for mode, order in plans.items():
                    calls, fresh, verdict = perform(task, specimen, order)
                    stats[group][mode].update(dict(solved=verdict["solved"], tasks=1,
                                                   with_rounds=int(n > 0), refused=verdict["refusal_ok"],
                                                   cost=sum(c["cost"] for c in calls)))
                if task["authorized"] and fresh:
                    prior[step] = key
    return stats


with TemporaryDirectory() as work:
    cases, digest, assess = load(work)
    print(json.dumps(evaluate()))
