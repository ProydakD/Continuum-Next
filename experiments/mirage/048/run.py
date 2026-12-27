"""Synthetic reader requirements, costs measured as visible code points."""
import json
from itertools import combinations


blocks = [
    ("Retry queue after lock clears", {"verb", "cause", "target"}),
    ("queue.py:42", {"source"}),
    ("Q7", {"id"}),
    ("Retry", {"verb"}),
    ("queue", {"target"}),
    ("lock busy", {"cause"}),
]
needs = [
    {"verb", "target", "cause"},
    {"verb", "source"},
    {"target", "id", "source"},
    {"cause", "id"},
]


def assess(selection):
    cost = len(" ".join(text for text, _ in selection))
    fields = set().union(*(roles for _, roles in selection))
    return cost, [int(required <= fields) for required in needs]


options = [assess(combo) for size in range(len(blocks) + 1)
           for combo in combinations(blocks, size)]
personal = max(min(cost for cost, served in options if served[i]) for i in range(len(needs)))
universal = min(cost for cost, served in options if all(served))
limit = personal * 5 // 4
prefixes = [assess(blocks[:n]) for n in range(len(blocks) + 1)]


def at_limit(layouts):
    return max(sum(served) for cost, served in layouts if cost <= limit)


print(json.dumps(dict(personal=personal, universal=universal, limit=limit,
                      shared_at_limit=at_limit(options), editor_at_limit=at_limit(prefixes),
                      requests=len(needs), options=len(options))))
