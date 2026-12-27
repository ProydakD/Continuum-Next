import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "181"))
from run import panel, emit, db
import json
from collections import defaultdict

pair, = json.loads(Path("experiments/tide/187/result.json").read_text("utf8"))["memory"]
plan, _ = panel(2)
groups = defaultdict(list)
for row in plan["notes"]:
    groups[row["source"]].append(row)


def contains_pair(rows):
    return any([a["group"], b["group"]] == pair and int(a["version"]) < int(b["version"])
               for a in rows for b in rows)


positive = [k for k, v in groups.items() if contains_pair(v)]
negative = [k for k, v in groups.items() if not contains_pair(v)]
db.execute("CREATE TABLE notes(workspace, src, kind, v INTEGER)")
queries = []
for ws, keys in enumerate((negative, positive)):
    for i, key in enumerate(keys):
        db.executemany("INSERT INTO notes VALUES(?,?,?,?)",
                       [(ws, i, x["group"], x["version"]) for x in groups[key]])
        queries.append((ws, i, contains_pair(groups[key])))


def lookup(ws, i, mode):
    return db.execute("""
        WITH history AS (SELECT * FROM notes WHERE src=? AND (? != 'scoped' OR workspace=?))
        SELECT CASE WHEN ?='guard' AND count(DISTINCT workspace)>1 THEN NULL
          ELSE EXISTS(SELECT 1 FROM history a JOIN history b ON a.v < b.v
                      WHERE a.kind=? AND b.kind=?) END FROM history
    """, (i, mode, ws, mode, *pair)).fetchone()[0]


results = {}
for mode in ("merged", "guard", "scoped"):
    answers = [(lookup(ws, i, mode), ok) for ws, i, ok in queries]
    results[mode] = dict(errors=sum(x is not None and x != ok for x, ok in answers),
                         answered=sum(x is not None for x, ok in answers),
                         retained_positive=sum(x == 1 and ok for x, ok in answers))
emit(total=len(queries), positives=len(positive), results=results)
