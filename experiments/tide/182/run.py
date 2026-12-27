import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "181"))
from run import panel, emit, db
from run import examples, python_merge, sql_merge

pairs = [(a, b) for a, b, _ in examples(2)]
recipes = [(p, s) for p in (0, 1) for s in (20, 1)]


def teacher(a, b, recipe):
    p, s = recipe
    if p:
        a, b = b, a
    return python_merge(a, b) if s == 20 else list(dict.fromkeys(a + b))[:5]


def diversity(pair):
    return len({tuple(sql_merge(*pair, *r)) for r in recipes})


probe = max(pairs, key=diversity)


def errors(pair):
    wrong = []
    for r in recipes:
        chosen = next(c for c in recipes if sql_merge(*pair, *c) == teacher(*pair, r))
        wrong.append(sum(sql_merge(*x, *chosen) != teacher(*x, r) for x in pairs if x != pair))
    return wrong


emit(first=errors(pairs[0]), selected=errors(probe), index=pairs.index(probe),
     diagnostic=sum(diversity(x) == 4 for x in pairs), total=len(pairs))
