import json
from itertools import combinations, permutations
from collections import Counter

orders = list(permutations(range(4)))
failures = [set(j for j in range(4) if mask & (1 << j)) for mask in range(1, 16)]
populations = list(combinations(failures, 2))


def cost(order, causes):
    return sum(min(order.index(t) + 1 for t in cause) for cause in causes)


def child(a, b, use_best):
    def priority(t):
        x, y = a.index(t), b.index(t)
        return (min(x, y) if use_best else 0, x + y, t)
    return tuple(sorted(a, key=priority))


scores = {"best": Counter(), "average": Counter()}
example = {}
for causes in populations:
    costs = {order: cost(order, causes) for order in orders}
    for a, b in combinations(orders, 2):
        price = costs[a]
        if price != costs[b]:
            continue
        for method in scores:
            new = child(a, b, method == "best")
            delta = costs[new] - price
            status = "win" if delta < 0 else "loss" if delta else "same"
            scores[method][status] += 1
            if method == "best" and delta:
                example.setdefault(status, {
                    "causes": list(map(sorted, causes)), "parents": [a, b],
                    "child": new, "costs": [price / 2, costs[new] / 2]})

print(json.dumps({"scores": scores, "examples": example}))
