"""Исполняем перестановки: сравнивается состояние, не текст и не номер проверки."""
from collections import Counter
from itertools import combinations, product
import json

from continuum_next.freshness import SourceChecks


def evidence(prefix):
    return {key: dict(id=key, source=prefix+("export" if key != "c" else "other"), actor=prefix,
                      conditions="lab", version="r1") for key in "abc"}


def replay(rows, events):
    checks = SourceChecks()
    for row in rows.values():
        checks.register(row)
    for target, action in events:
        item = dict(target=target, actor="witness", conditions="other" if action == "env" else "lab",
                    verdict="unavailable" if action == "off" else "checked", reason="observation")
        if action != "off":
            item["version"] = "r2" if action == "new" else "r1"
        checks.apply(item, rows)
    return tuple(checks.state(key) for key in rows)


events = list(product("abc", ["ok", "new", "env", "off"]))
old, fresh = evidence("old"), evidence("fresh")
metrics = Counter()
first = None
for a, b in combinations(events, 2):
    exchange = replay(old, [a, b]) == replay(old, [b, a])
    distinct = a[0] != b[0]
    apart = fresh[a[0]]["source"] != fresh[b[0]]["source"]
    metrics["commuting_pairs"] += exchange
    metrics["pairs"] += 1
    for pre, post in product(events, repeat=2):
        left = replay(fresh, [pre, a, b, post])
        right = replay(fresh, [pre, b, a, post])
        truth = left == right
        metrics["tests"] += 1
        metrics["equivalent"] += truth
        for label, permit in (("dance", exchange), ("targets", distinct), ("sources", apart)):
            metrics[label+"_safe"] += permit and truth
            metrics[label+"_unsafe"] += permit and not truth
        if exchange and not truth and first is None:
            first = dict(pre=pre, pair=[a, b], post=post, left=left, right=right)
print(json.dumps(dict(metrics=metrics, counterexample=first)))
