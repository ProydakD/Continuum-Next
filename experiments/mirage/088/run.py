from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.demo import impact_scenario
from continuum_next.store import Store


def cut(spans, left, right, dest):
    return [(dest + max(a, left) - left, dest + min(b, right) - left, owner)
            for a, b, owner in spans if a < right and left < b]


def lookup(spans, left, right):
    matches = {owner for a, b, owner in spans if a < right and left < b}
    return next(iter(matches)) if len(matches) == 1 else None


with TemporaryDirectory(dir=".") as scratch:
    path = Path(scratch) / "impact.db"
    impact_scenario(path)
    with closing(sqlite3.connect(path)) as db:
        ids = [row[0] for row in db.execute(
            "SELECT task_id FROM events GROUP BY task_id ORDER BY MIN(seq)")]
    store = Store(path)
    pages = {k: store.handoff(k, revision=3)["claims"][-1]["text"] for k in ids}
    states = {k: store.handoff(k)["claims"][-1]["state"] for k in ids}

original = ""
spans = []
for k, text in pages.items():
    spans.append((len(original), len(original) + len(text), k))
    original += text
assembled = ""
moved = []
order = ids[::-1] + [ids[-1]]
for k in order:
    start, stop, _ = spans[ids.index(k)]
    moved.extend(cut(spans, start, stop, len(assembled)))
    assembled += original[start:stop]
observed = Counter()
wrong = unique = cross = stale_map_errors = cursor = 0
for i, k in enumerate(order):
    size = len(pages[k])
    if i:
        cross += lookup(moved, cursor - 4, cursor + 4) is not None
    for start in range(cursor, cursor + size):
        for stop in range(start + 8, cursor + size + 1):
            fragment = assembled[start:stop]
            unique += sum(fragment in text for text in pages.values()) == 1
            owner = lookup(moved, start, stop)
            wrong += owner != k
            observed[states[owner]] += 1
            if i < len(ids):
                stale_map_errors += states[lookup(spans, start, stop)] != states[k]
    cursor += size
print(json.dumps(dict(states=observed, clients=len(ids), spans=len(moved), wrong=wrong,
                      text_unique=unique, false_cross=cross, joins=len(order)-1,
                      untracked_state_errors=stale_map_errors,
                      reversal_preserves_text=assembled[:len(original)] == original)))
