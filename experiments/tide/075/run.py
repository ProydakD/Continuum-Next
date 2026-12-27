import json
from collections import Counter
from importlib import import_module

model = import_module("experiments.tide.074.run")
files = model.corpus()

def propose(idx, row):
    left, _, votes, _ = idx
    choices = []
    for i, (a, c) in enumerate(zip(row, row[1:]), 1):
        base, y = model.suggest(idx, a, c)
        choices.append((left[a][c], -votes[a, c][y], i, y, base))
    count, _, i, y, _ = min(choices)
    _, _, j, _, base = min(choices, key=lambda x: (x[0], x[2]))
    return (i, y) if not count and y is not None else None, (j, base)


if __name__ == '__main__':
    score = Counter()
    for path, rows in files.items():
        idx = model.index(v for k, v in files.items() if k != path)
        for row in rows:
            score['clean'] += 1
            score['false'] += propose(idx, row)[0] is not None
            for i in range(1, len(row)-1):
                guess, base = propose(idx, row[:i] + row[i+1:])
                score['missing'] += 1
                score['proposed'] += guess is not None
                score['exact'] += guess == (i, row[i])
                score['control'] += base == (i, row[i])
    print(json.dumps(score))
