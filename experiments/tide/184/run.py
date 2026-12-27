import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "181"))
from run import panel, emit, db
import json


def changes(b):
    yield b
    yield dict(b, repeat=int(b["repeat"]))
    yield {k: v for k, v in b.items() if k != "source"}
    yield dict(b, extra=None)


def reference(a, b):
    return a == b and type(a.get("repeat")) is bool


def equal(a, b, typed, complete):
    return db.execute("""
        WITH x AS (SELECT * FROM json_each(?)), y AS (SELECT * FROM json_each(?))
        SELECT NOT EXISTS (
            SELECT 1 FROM x JOIN y USING(key)
            WHERE x.value IS NOT y.value OR (? AND x.type != y.type)
        ) AND (NOT ? OR (
            (SELECT count(*) FROM x JOIN y USING(key)) = (SELECT count(*) FROM x)
            AND (SELECT count(*) FROM x) = (SELECT count(*) FROM y)
        ))
    """, (json.dumps(a), json.dumps(b), typed, complete)).fetchone()[0]


old = panel(1)[0]["cases"][0]["expected"]
fits = [(t, c) for t in (0, 1) for c in (0, 1)
        if all(equal(a, old, t, c) == reference(a, old) for a in changes(old))]
pairs = []
for case in panel(2)[0]["cases"]:
    b = case["expected"]
    pairs.extend((a, b) for a in (*changes(b), dict(reversed(b.items()))))
emit(fits=fits, tests=len(pairs), plain=sum((a == b) != reference(a, b) for a, b in pairs),
     sql=[sum(equal(a, b, *r) != reference(a, b) for a, b in pairs) for r in fits],
     canonical=sum((json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True))
                   != reference(a, b) for a, b in pairs))
