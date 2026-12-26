"""Цена вопроса: сокращение неопределённости именно решения, а не карты."""
from collections import Counter
from functools import lru_cache
from itertools import product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path("tests").resolve()))
from test_273_pairs import current, Sample, compare


now = current()
worlds = tuple(product(("main", "other"), repeat=4))


def winner(mapping, sides, scopes):
    items = [Sample("known", "main", "meter", "ab", "a")]
    for i, method in enumerate(mapping):
        name = "meter" if i % 2 else "variant"
        items.append(Sample(f"unknown{i}", method, name, scopes[i], sides[i]))
    expected, actual = compare(now, items, "supports")
    assert expected == actual
    return actual[-1]


def survey(winners, optimal):
    @lru_cache(None)
    def tree(pool):
        choices = {winners[w] for w in pool}
        if len(choices) == 1:
            return 0, (None, choices.pop())
        candidates = []
        for i in range(4):
            groups = [tuple(w for w in pool if w[i] == method) for method in ("main", "other")]
            if all(groups):
                children = [tree(g) for g in groups]
                cost = len(pool) + sum(child[0] for child in children)
                candidates.append((cost, (i, [child[1] for child in children])))
                if not optimal:
                    break
        return min(candidates, key=lambda x: x[0])

    cost, root = tree(worlds)
    calls = errors = 0
    for w in worlds:
        question, answer = root
        while question is not None:
            calls += 1
            question, answer = answer[int(w[question] == "other")]
        errors += answer != winners[w]
    assert cost == calls
    return calls, errors


totals = Counter()
for sides, scopes in product(("aaab", "aaba", "aabb", "baab", "bbba", "bbbb"),
                             (("ab",) * 4, ("abc", "ab", "abc", "ab"))):
    winners = {w: winner(w, sides, scopes) for w in worlds}
    partial = winner([None] * 4, sides, scopes)
    ordered, misses = survey(winners, False)
    best, errors = survey(winners, True)
    totals.update(dict(tasks=1, worlds=len(worlds), enumerate_calls=len(worlds), ordered=ordered,
                       ordered_errors=misses, all_questions=4 * len(worlds), adaptive=best,
                       adaptive_errors=errors, replay_errors=sum(v != partial for v in winners.values())))
print(json.dumps(totals))
