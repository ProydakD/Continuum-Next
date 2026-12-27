import json
from collections import Counter
from importlib import import_module

model = import_module("experiments.tide.074.run")
files = model.corpus()
carousel = import_module("experiments.tide.079.run")


def panel(idx, contexts):
    return {pair: carousel.order(idx, *pair) for pair in contexts}


score = Counter()
for path, rows in files.items():
    train = {k: v for k, v in files.items() if k != path}
    triples = [t for row in rows for t in zip(row, row[1:], row[2:])]
    contexts = sorted({(a, c) for a, _, c in triples})
    if not contexts:
        continue
    sender = panel(model.index(train.values()), contexts)
    for absent in train:
        receiver = panel(model.index(v for k, v in train.items() if k != absent), contexts)
        score['pairs_exchanged'] += len(contexts)
        score['visible_ids'] += sum(len(r[:3]) for r in sender.values())
        score['full_ids'] += sum(map(len, sender.values()))
        for a, b, c in triples:
            score['cases'] += 1
            old = sender[a, c]
            new = receiver[a, c]
            if b not in old[:3]:
                continue
            slot = old.index(b)
            answer = new[slot] if len(new) > slot else None
            for key, accept in [('blind', True), ('full', old == new), ('panel', old[:3] == new[:3])]:
                if accept:
                    score[key + '_ok'] += answer == b
                    score[key + '_wrong'] += answer != b
print(json.dumps(score))
