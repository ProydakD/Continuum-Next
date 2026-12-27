import json
from itertools import product


def trial(costs, ttl, sliced):
    delays, waste, switches = [], [], 0
    for pauses, request in product(product(range(1, 5), repeat=2), range(len(costs))):
        done = [0] * len(costs)
        cursor = 0
        for period, budget in enumerate(pauses):
            if period and not ttl:
                done = [0] * len(costs)
            previous = None
            for _ in range(budget):
                while done[cursor] == costs[cursor]:
                    cursor = (cursor + 1) % len(costs)
                switches += previous is not None and previous != cursor
                previous = cursor
                done[cursor] += 1
                if sliced:
                    cursor = (cursor + 1) % len(costs)
        delays.append(costs[request] - done[request])
        waste.append(sum(pauses) - done[request])
    return dict(count=len(delays), worst=max(delays), total_wait=sum(delays),
                unused=sum(waste), switches=switches)


print(json.dumps({label: {name: trial(costs, ttl, sliced)
                         for name, sliced in (("serial", False), ("sliced", True))}
                  for label, costs, ttl in (("equal", (4, 4, 4), True),
                                           ("unequal", (2, 3, 8), True),
                                           ("expires", (4, 4, 4), False))}))
