"""Перенос запрета посредством индукции минимальных достаточных масок."""
from itertools import product, combinations
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path("tests").resolve()))
from test_273_pairs import Sample, compare, pairwise, current, CONFLICT


def relations(left, right):
    return (left.method is None or right.method is None, left.method == right.method,
            left.signature == right.signature, set(left.hypotheses) == set(right.hypotheses),
            left.excluded == right.excluded)


def accepts(pattern, row):
    return all(a is None or a == b for a, b in zip(pattern, row))


def induce(cases, missing):
    # Минимальность по включению: удаление любого ограничения даст ложный запрет.
    rules = []
    for mask in product((False, True, None), repeat=5):
        if not missing and mask[0] is not None:
            continue
        labels = {blocked for row, blocked in cases if accepts(mask, row)}
        if labels == {True}:
            rules.append(mask)
    return [p for p in rules if not any(q != p and accepts(q, p) for q in rules)]


def variants(key):
    return [Sample(key, *row) for row in product((None, "main", "other"), ("east", "west"), ("ba", "abc"), "ab")]


def external(item):
    table = {None: None, "main": "vine", "other": "petal", "east": "fern", "west": "grass",
             "a": "x", "b": "y", "c": "z"}
    return Sample(item.key, table[item.method], table[item.signature],
                  "".join(table[h] for h in item.hypotheses[::-1]), table[item.excluded])


def evaluate(accept):
    missed = extra = true = total = 0
    fixed = Sample("first", "main", "east", "ab", "a")
    for x, y in product(variants("second"), variants("third")):
        triple = [fixed, x, y]
        oracle = pairwise(triple)[0]
        foreign = list(map(external, reversed(triple)))
        predicted = {s.key for a, b in combinations(foreign, 2) if accept(relations(a, b)) for s in (a, b)}
        for s in triple:
            wanted = oracle["try." + s.key][1] == CONFLICT
            total += 1
            true += wanted
            missed += wanted and s.key not in predicted
            extra += not wanted and s.key in predicted
    return dict(records=total, blocked=true, missed=missed, extra=extra)


train = []
now = current()
for a, b in product(variants("first"), variants("second")):
    if a.method is None and b.method is None:
        continue  # policy требует хотя бы одну привязку к донору
    _, answer = compare(now, [a, b], "supports")
    train.append((relations(a, b), answer[0]["try.first"][1] == CONFLICT))

results = {"signature": evaluate(lambda r: r[2] and r[3] and not r[4]), "pairs": len(train)}
for key, presence in [("explicit", True), ("erased", False)]:
    learned = induce(train, presence)
    results[key] = dict(masks=learned, **evaluate(lambda row: any(accepts(m, row) for m in learned)))
print(json.dumps(results))
