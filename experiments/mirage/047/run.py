"""Each letter denotes a synthetic source, never its original narrative."""
from itertools import combinations, product
import json


def supports(expr):
    if isinstance(expr, str):
        return {frozenset(expr)}
    op, a, b = expr
    left, right = supports(a), supports(b)
    terms = left | right if op == "or" else {x | y for x, y in product(left, right)}
    return {t for t in terms if not any(other < t for other in terms)}


def evaluate(expr, live):
    if isinstance(expr, str):
        return expr in live
    op, a, b = expr
    x, y = evaluate(a, live), evaluate(b, live)
    return x and y if op == "and" else x or y


stats = {k: dict(lost=0, stale=0) for k in ("cascade", "any", "sets")}
sources = set("abcdef")
cases = peak = 0
for ops in product(("or", "and"), repeat=6):
    p, q, r, s, t, u = ops
    rule = (u, (t, (p, "a", "b"), (q, "c", "d")), (s, (r, "e", "f"), "a"))
    terms = supports(rule)
    peak = max(peak, len(terms))
    for size in range(1, len(sources) + 1):
        for removed in combinations(sorted(sources), size):
            live = sources.difference(removed)
            truth = evaluate(rule, live)
            decisions = dict(cascade=sources <= live, any=bool(sources & live),
                             sets=any(term <= live for term in terms))
            for method, keep in decisions.items():
                stats[method]["lost"] += truth and not keep
                stats[method]["stale"] += keep and not truth
            cases += 1
print(json.dumps(dict(cases=cases, peak_terms=peak, methods=stats)))
