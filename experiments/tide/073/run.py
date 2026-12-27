import json
from collections import Counter
from importlib import import_module

source = import_module("experiments.tide.071.run")
rows = source.corpus()

def triples(row):
    return zip(row, row[1:], row[2:])


stats = Counter()
for k, row in enumerate(rows):
    train = rows[:k] + rows[k+1:]
    _, edges = source.calendar(train)
    _, back = source.calendar([r[::-1] for r in train])
    fragments = Counter(t for r in train for t in triples(r))
    for a, b, c in triples(row):
        base = source.mode(edges[a] + back[c])
        local = Counter({y: n for (x, y, z), n in fragments.items() if (x, z) == (a, c)})
        edit = source.mode(local) if local else base
        for scope in (['all', 'novel'] if row not in train else ['all']):
            stats[scope] += 1
            stats[scope + '_both'] += bool(local)
            stats[scope + '_sum'] += base == b
            stats[scope + '_editor'] += edit == b
print(json.dumps(stats))
