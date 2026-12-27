from collections import Counter, defaultdict
from importlib import import_module
from itertools import combinations
import json

dag = import_module("experiments.tide.099.run")
grid = dag.lab.grid


def answers(i, t, a, questions):
    return tuple(grid[i] in {"T": t, "A": a}[q] for q in questions)


def compile_protocol(rows):
    for size in range(3):
        for chosen in combinations(("T", "A"), size):
            table = defaultdict(set)
            for i, t, a, actual in rows:
                table[answers(i, t, a, chosen)].add(actual)
            if all(len(values) == 1 for values in table.values()):
                return chosen, {obs: next(iter(values)) for obs, values in table.items()}
    raise AssertionError("two local questions insufficient")


def build():
    known = dag.drift.train(dag.lab.histories())
    examples = defaultdict(list)
    for k, x, t, a in dag.trials():
        if k in known:
            examples[k].append((k[0], t, a, x))
    return {k: compile_protocol(rows) for k, rows in examples.items()}


if __name__ == "__main__":
    protocols = build()
    counts = Counter()
    budget = 0
    for t in dag.lab.histories():
        for size in range(5):
            for subset in combinations(grid, size):
                a = ((2, 0), *subset)
                row = tuple(dag.coupled(t, a))
                for i, x in enumerate(row):
                    key = i, row[:i] + row[i+1:]
                    questions, table = protocols.get(key, (("T", "A"), None))
                    obs = answers(i, t, a, questions)
                    budget += len(obs)
                    if table is None or obs not in table:
                        budget += 2 - len(obs)
                        predicted = all(answers(i, t, a, ("T", "A")))
                        counts["fallback"] += 1
                    else:
                        predicted = table[obs]
                        counts["compiled"] += 1
                    counts["wrong"] += int(predicted != (x == "included"))
    total = counts["fallback"] + counts["compiled"]
    print(json.dumps(dict(counts=counts, local=budget, both=2*total, direct=total,
                          recipes=Counter("+".join(q) or "none" for q, _ in protocols.values()))))
