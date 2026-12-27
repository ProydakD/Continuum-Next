import json
import sqlite3
from pathlib import Path
from itertools import zip_longest

db = sqlite3.connect(":memory:")


def panel(n):
    folder = Path(f"artifacts/comparison-{n:02}")
    plan = json.loads((folder / "plan.json").read_text("utf8"))
    trials = list(map(json.loads, (folder / "trials.jsonl").read_text("utf8").splitlines()))
    return plan, trials


def emit(**metrics):
    print(json.dumps(metrics, ensure_ascii=False))


def python_merge(a, b):
    # Собственная реализация контракта experiments/comparison.py:combine
    return list(dict.fromkeys(x for pair in zip_longest(a, b) for x in pair if x))[:5]


def sql_merge(a, b, priority, stride):
    rows = db.execute("""
        WITH stream AS (
          SELECT key AS pos, 0 AS lane, value AS id FROM json_each(?)
          UNION ALL SELECT key, 1, value FROM json_each(?)
        )
        SELECT id FROM stream GROUP BY id
        ORDER BY min(pos * ? + (lane != ?) * 10) LIMIT 5
    """, (json.dumps(a), json.dumps(b), stride, priority))
    return [x for x, in rows]


def examples(n):
    cases = {}
    for trial in panel(n)[1]:
        cases.setdefault(trial["case"], {})[trial["arm"]] = trial["ids"]
    return [(r["palace"], r["continuum"], r["both"]) for r in cases.values()]


if __name__ == "__main__":
    train = examples(1)
    test = examples(2)
    recipes = [(lane, stride) for lane in (0, 1) for stride in (1, 20)]
    memory = [(a, b, python_merge(a, b)) for a, b, _ in train]
    fits = [r for r in recipes if all(sql_merge(a, b, *r) == y for a, b, y in memory)]

    def hits(r):
        return sum(sql_merge(a, b, *r) == y for a, b, y in test)

    emit(train_match=sum(x == y for x, y in zip(train, memory)),
         fits=fits, test=len(test), control=hits((1, 20)), matches=[hits(r) for r in fits])
