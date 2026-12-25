"""Контроль группировки: сравнить множество спорных строк с попарным правилом для трёх опытов."""
from hashlib import sha256
from itertools import combinations, product
import json
from pathlib import Path
import sys

sys.path.insert(0, ".")
from continuum_next import __version__, planning_history


def expected(rows, targets):
    marked = set()
    for i, j in combinations(range(len(rows)), 2):
        x, y = rows[i], rows[j]
        same = x[0] == y[0] if x[0] and y[0] else x[1] == y[1]
        if same and targets[i] == targets[j] and set(x[2]) == set(y[2]) and set(x[3]) != set(y[3]):
            marked.update([str(i), str(j)])
    return marked


def observed(rows, targets):
    reports = [dict(experiment=str(i), version=version, conditions=conditions, excludes=list(rows[i][3]))
               for i, (version, conditions) in enumerate(targets)]
    plans = {str(i): dict(text=r[1], hypotheses=list(r[2])) for i, r in enumerate(rows)}
    bindings = {str(i): dict(method=r[0]) for i, r in enumerate(rows) if r[0]}
    return {entry["experiment"] for group in planning_history.conflict_groups(reports, plans, bindings)
            for entry in group}


def main():
    cases = list(product((None, "X", "Y"), ("p", "q"), ("AB", "BA", "AC"), ("", "A")))
    count = 0
    for rows in product(cases, repeat=3):
        for last in (("v1", "lab"), ("v2", "lab"), ("v1", "field")):
            targets = (("v1", "lab"), ("v1", "lab"), last)
            actual = observed(rows, targets)
            wanted = expected(rows, targets)
            if actual != wanted:
                raise ValueError((rows, targets, wanted, actual))
            count += 1
    digest = sha256(Path(planning_history.__file__).read_bytes()).hexdigest()
    print(json.dumps(dict(version=__version__, planning_history_sha256=digest, triples=count, differences=0)))


if __name__ == "__main__":
    main()
