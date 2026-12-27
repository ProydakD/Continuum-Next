"""Enumerate ordered pairs of fictional four-slot calendars."""
from collections import Counter
from itertools import product
import json


def measure(summarize):
    counts = Counter()
    mistakes = total = 0
    for a, b in product(list(product((0, 1), repeat=4)), repeat=2):
        overlap = "".join(str(x & y) for x, y in zip(a, b))
        saved = summarize(overlap)
        counts[saved] += 1
        for duration in range(1, 5):
            truth = any(all(a[j] and b[j] for j in range(i, i + duration))
                        for i in range(5 - duration))
            mistakes += (saved >= duration) != truth
            total += 1
    return dict(queries=total, errors=mistakes, smallest_group=min(counts.values()),
                unique=sum(n == 1 for n in counts.values()), groups=dict(counts))


print(json.dumps({
    "volume": measure(lambda s: s.count("1")),
    "run": measure(lambda s: max(map(len, s.split("0")))),
}))
