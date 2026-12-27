import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "181"))
from run import panel, emit, db

old, _ = panel(1)
db.execute("CREATE TABLE notes(task, src, version, kind)")
db.execute("CREATE TABLE cases(task, again)")
db.executemany("INSERT INTO notes VALUES(?,?,?,?)", [
    (x["case"], x["source"], int(x["version"]), x["group"]) for x in old["notes"]])
db.executemany("INSERT INTO cases VALUES(?,?)", [
    (x["id"], x["expected"]["repeat"]) for x in old["cases"]])
memory = list(db.execute("""
    SELECT a.kind, b.kind FROM notes a JOIN notes b USING(task, src)
    JOIN cases c USING(task) WHERE a.version < b.version
    GROUP BY a.kind, b.kind
    HAVING min(again) = 1 AND count(DISTINCT task) = (SELECT sum(again) FROM cases)
    ORDER BY 1,2
"""))
new, trials = panel(2)
notes = {x["id"]: x for x in new["notes"]}
truth = {x["id"]: x["expected"]["repeat"] for x in new["cases"]}
counts = {"pair": [0, 0], "update": [0, 0]}
for trial in trials:
    visible = [notes[k] for k in trial["ids"]]
    linked = any(a["source"] == b["source"] and int(a["version"]) < int(b["version"])
                 and (a["group"], b["group"]) in memory for a in visible for b in visible)
    for rule, value in [("pair", linked), ("update", any(x["group"] == "update" for x in visible))]:
        expected = truth[trial["case"]]
        counts[rule][int(expected)] += expected != value
emit(memory=memory, fp_fn=counts, positive=sum(truth.values())*3, total=len(trials))
