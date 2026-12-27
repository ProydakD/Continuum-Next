"""Доли в шестых долях запуска, строгая выгода ухода."""
import json
from itertools import permutations, product


def cost(requests, coalition):
    union = 0
    for i in coalition:
        union |= requests[i]
    return (union.bit_count() + 1) // 2


teams = range(3)
groups = [[i for i in teams if mask >> i & 1] for mask in range(1, 7)]
counts = dict(equal=0, histories=0)
example = None
for requests in product(range(1, 8), repeat=3):
    fees = [0] * 3
    for order in permutations(teams):
        for k, i in enumerate(order):
            fees[i] += cost(requests, order[:k+1]) - cost(requests, order[:k])
    bill = cost(requests, teams)
    assert sum(fees) == 6 * bill
    for policy, shares in [("equal", [2 * bill] * 3), ("histories", fees)]:
        for group in groups:
            if sum(shares[i] for i in group) > 6 * cost(requests, group):
                counts[policy] += 1
                if policy == "histories" and not example:
                    example = dict(requests=requests, fees=fees, group=group)
                break
print(json.dumps(dict(unstable=counts, example=example)))
