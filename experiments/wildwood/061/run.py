"""Можно ли определить роль прибора, не зная ни одного слова?"""
from itertools import permutations
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path("tests").resolve()))
from test_270_planning import plan
from continuum_next.planning import parse_experiment


def signature(row, mapping):
    return sorted(tuple(sorted(mapping[h] for h in outcome["excludes"])) for outcome in row["outcomes"])


def test(panel, alphabet):
    for row in panel:
        parse_experiment(row, dict.fromkeys(alphabet))
    names = "луна волна сосна риф".split()[:len(alphabet)]
    identity = dict(zip(names, names))
    totals = dict(cases=0, unique=0, wrong=0, position_correct=0, ambiguity={})
    for translation in permutations(names):
        for order in permutations(range(len(panel))):
            new = [signature(panel[k], dict(zip(alphabet, translation))) for k in order]
            # В новой сессии доступны лишь цепочки множеств. Не передаём даже метки исходов.
            candidates = [set() for _ in panel]
            for renamed in permutations(identity):
                image = [signature(row, dict(zip(alphabet, renamed))) for row in panel]
                for placement in permutations(range(len(panel))):
                    if [image[k] for k in placement] == new:
                        for index, key in enumerate(placement):
                            candidates[index].add(key)
            for index, (choices, expected) in enumerate(zip(candidates, order)):
                assert expected in choices
                size = str(len(choices))
                totals["cases"] += 1
                totals["unique"] += len(choices) == 1
                totals["wrong"] += len(choices) == 1 and choices != {expected}
                totals["position_correct"] += index == expected
                totals["ambiguity"][size] = totals["ambiguity"].get(size, 0) + 1
    return totals


asymmetric = [plan(key, hypotheses=list("abcd"), outcomes=[
    dict(id="x", excludes=list(left)), dict(id="y", excludes=list(right))])
    for key, left, right in [("a", "a", "bcd"), ("b", "ab", "cd"), ("c", "a", "bc")]]
print(json.dumps(dict(sensors=test([plan(h) for h in "abc"], "abc"), foil=test(asymmetric, "abcd"))))
