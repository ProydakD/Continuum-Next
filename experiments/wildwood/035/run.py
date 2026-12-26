"""Исчерпывающий поиск расписания на малой модели, не запуск тестов из suite."""
from collections import Counter
from itertools import combinations, product
import json
import sys

sys.path.insert(0, "tests")
from test_273_pairs import ask, current, link, packet
from test_273_history import CONFLICT, fact, plan, reading


def participants(edges):
    return {i for pair in edges for i in pair}


def minimum(edges):
    for k in range(len(edges) + 1):
        for choices in combinations(edges, k):
            if participants(choices) == participants(edges):
                return choices


def greedy(edges):
    need = participants(edges)
    while need:
        pair = max(edges, key=lambda e: len(need.intersection(e)))
        need.difference_update(pair)
        yield pair


def evaluate(methods, titles, sides):
    links = [link("now", "scan.b", "main")]
    designs, entries = [], [fact("extra", "a", "contradicts", conditions="stage")]
    for i, method in enumerate(methods):
        tag = f"obs{i}"
        designs.append(plan(tag, titles[i]))
        entries.extend(reading(tag, sides[i], "yes" if sides[i] == "b" else "no"))
        if method != "-":
            links.append(link("past", tag, "main" if method == "M" else "other"))
    result = ask(current(), packet("past", designs, entries), links)
    return {int(row["attempt"].removeprefix("try.obs")) for row in result["observations"]
            if row["reason"] == CONFLICT}


scores = Counter()
example = None
for methods, titles, sides in product(("MMMMMM", "M-NM-N", "M--NMN", "MN-MN-", "MMNN--"),
                                      ("XXXXXX", "XYXXYY", "XYZXYZ"), product("ab", repeat=6)):
    truth = evaluate(methods, titles, sides)
    pairs = []
    for i, j in combinations(range(6), 2):
        tags = titles if "-" in (methods[i], methods[j]) else methods
        if tags[i] == tags[j] and sides[i] != sides[j]:
            pairs.append((i, j))
    first = {next(p for p in pairs if i in p) for i in participants(pairs)}
    exact, quick = minimum(pairs), list(greedy(pairs))
    scores.update(trials=1, disputes=int(bool(truth)), all_pairs=len(pairs), first=len(first),
                  optimum=len(exact), greedy=len(quick), improved=int(len(exact) < len(quick)),
                  disagreements=int(participants(exact) != truth))
    if not example and len(exact) < len(quick):
        example = dict(methods=methods, titles=titles, sides="".join(sides), exact=exact, greedy=quick)
print(json.dumps(dict(metrics=scores, example=example)))
