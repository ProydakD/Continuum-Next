import json
from collections import Counter
from importlib import import_module

model = import_module("experiments.tide.074.run")
files = model.corpus()

def receipt(row):
    return sum(row), sum(i * y for i, y in enumerate(row))


def insertions(row, total):
    y = total - sum(row)
    for i in range(1, len(row)):
        yield i, row[:i] + (y,) + row[i:]


if __name__ == '__main__':
    score = Counter()
    for path, rows in files.items():
        _, _, votes, _ = model.index(v for k, v in files.items() if k != path)
        for row in rows:
            ticket = receipt(row)
            for i in range(1, len(row)-1):
                damaged = row[:i] + row[i+1:]
                choices = list(insertions(damaged, ticket[0]))
                pick = max(choices, key=lambda x: votes[x[1][x[0]-1], x[1][x[0]+1]][x[1][x[0]]])
                matches = {r for _, r in choices if receipt(r) == ticket}
                score['cases'] += 1
                score['one_cell_votes'] += pick[1] == row
                score['two_cells'] += matches == {row}
                score['ambiguous'] += len(matches) > 1
    print(json.dumps(score))
