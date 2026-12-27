import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "181"))
from run import panel, emit, db
from collections import defaultdict
import json

verified, revised = json.loads(Path("experiments/tide/187/result.json").read_text("utf8"))["memory"][0]


def histories(n):
    notes = defaultdict(list)
    for x in panel(n)[0]["notes"]:
        notes[x["source"]].append((int(x["version"]), x["group"]))
    for rows in notes.values():
        events = [g if g in (verified, revised) else "other" for _, g in sorted(rows)]
        count = len(events)
        if verified in events and revised in events:
            events += [verified, revised]
        yield events, count


def snapshot(events):
    # Индекс последней принятой проверки и последней правки.
    return db.execute("""
        WITH ends AS (SELECT max(key) FILTER (WHERE value=?) AS v,
                             max(key) FILTER (WHERE value=?) AS r FROM json_each(?))
        SELECT CASE WHEN v IS NULL THEN 0 WHEN r>v THEN 2 ELSE 1 END FROM ends
    """, (verified, revised, json.dumps(events))).fetchone()[0]


transitions = {}
for events, _ in histories(1):
    for i, event in enumerate(events):
        before, after = snapshot(events[:i]), snapshot(events[:i+1])
        assert transitions.setdefault((before, event), after) == after

total = errors = unknown = positive = cleared = permanent = added = 0
for events, original in histories(2):
    state = 0
    seen = alarm = False
    for i, event in enumerate(events, 1):
        previous = state
        state = transitions.get((state, event))
        expected = snapshot(events[:i])
        alarm |= seen and event == revised
        seen |= event == verified
        total += 1
        added += i > original
        positive += expected == 2
        cleared += previous == 2 and expected == 1
        unknown += state is None
        errors += state != expected
        permanent += alarm != (expected == 2)
emit(transitions=len(transitions), total=total, added=added, positive=positive, cleared=cleared,
     unknown=unknown, errors=errors, permanent_errors=permanent)
