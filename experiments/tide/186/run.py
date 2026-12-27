import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "181"))
from run import panel, emit, db
from collections import defaultdict


def queues(n):
    plan, trials = panel(n)
    notes = {x["id"]: x for x in plan["notes"]}
    targets = {x["id"]: x["target"] for x in plan["cases"]}
    for trial in trials:
        rows = [notes[k] for k in trial["ids"]]
        items = []
        for i, x in enumerate(rows):
            newest = not any(z["source"] == x["source"] and z["version"] > x["version"] for z in rows)
            items.append((x["id"], (i, newest), len(x["text"].encode()) + 1))
        yield items, targets[trial["case"]]


history = defaultdict(list)
for items, target in queues(1):
    for key, feature, size in items:
        history[feature].append(key == target)


def weight(feature):
    hits = history[feature]
    return (sum(hits) + 1) * 10000 // (len(hits) + 2)


def pack(items):
    db.execute("DELETE FROM candidates")
    db.executemany("INSERT INTO candidates VALUES(?,?,?)",
                   [(1 << i, size, weight(f)) for i, (_, f, size) in enumerate(items)])
    return db.execute("""
        WITH RECURSIVE subsets(mask) AS
        (VALUES(0) UNION ALL SELECT mask+1 FROM subsets WHERE mask+1 < ?)
        SELECT mask FROM subsets CROSS JOIN candidates
        GROUP BY mask HAVING sum(iif(mask & bit, size, 0)) <= 512
        ORDER BY sum(iif(mask & bit, score, 0)) DESC, mask LIMIT 1
    """, (1 << len(items),)).fetchone()[0]


db.execute("CREATE TABLE candidates(bit, size, score)")
wins = losses = base = overflow = available = 0
for items, target in queues(2):
    rest = 512
    greedy = []
    for key, _, size in items:
        if size <= rest:
            greedy.append(key)
            rest -= size
    mask = pack(items)
    chosen = {key: size for i, (key, _, size) in enumerate(items) if mask & (1 << i)}
    available += any(key == target for key, _, _ in items)
    base += target in greedy
    wins += target in chosen and target not in greedy
    losses += target not in chosen and target in greedy
    overflow += sum(chosen.values()) > 512
emit(available=available, greedy=base, sql=base+wins-losses, wins=wins, losses=losses,
     overflow=overflow)
