import json
from itertools import combinations, product

# Канал, формат, кэш, наличие истории
worlds = list(product(range(2), repeat=4))
pilot = [w for w in worlds if w[0] == w[1]]
untried = [w for w in worlds if w not in pilot]
causes = [axes for size in (1, 2) for axes in combinations(range(4), size)]


def effect(w, axes):
    return int(all(w[i] for i in axes))


def consistent(measure):
    return [c for c in causes if all(effect(w, c) == measure(w) for w in pilot)]


outcome = {"split": [], "first": []}
for truth in causes:
    options = consistent(lambda w: effect(w, truth))
    if len(options) < 2:
        continue

    def imbalance(w):
        return abs(len(options) - 2 * sum(effect(w, c) for c in options))

    for name, w in [("split", min(untried, key=imbalance)), ("first", untried[0])]:
        left = [c for c in options if effect(w, c) == effect(w, truth)]
        outcome[name].append(len(left))

print(json.dumps({
    "ambiguous": len(outcome["first"]),
    "attempts": {name: {"unique": rows.count(1), "sum_remaining": sum(rows)}
                 for name, rows in outcome.items()},
    "xor_cache_history": consistent(lambda w: w[2] ^ w[3]),
    "xor_channel_format": consistent(lambda w: w[0] ^ w[1]),
}))
