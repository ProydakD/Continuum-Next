import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "181"))
from run import panel, emit, db
import json
import re

rule, = json.loads(Path("experiments/tide/187/result.json").read_text("utf8"))["memory"]
plan, trials = panel(2)
cases = {x["id"]: x for x in plan["cases"]}
notes = {x["id"]: x for x in plan["notes"]}
db.execute("CREATE TABLE notes(src, kind, version INTEGER)")
db.execute("CREATE INDEX src ON notes(src)")
db.executemany("INSERT INTO notes VALUES(?,?,?)",
               [(x["source"], x["group"], x["version"]) for x in notes.values()])


def check(src):
    return db.execute("""
        SELECT EXISTS(SELECT 1 FROM notes a JOIN notes b USING(src)
        WHERE src=? AND a.kind=? AND b.kind=? AND a.version < b.version)
    """, (src, *rule)).fetchone()[0]


def words(text):
    return set(re.findall(r"\w{4,}", text.casefold()))


def pick(visible, query):
    def score(x):
        return len(words(x["title"] + " " + x["text"]) & words(query))

    return max(visible, key=score)["source"]


errors = {"first": [0, 0], "words": [0, 0], "local": [0, 0]}
for trial in trials:
    c = cases[trial["case"]]
    expected = c["expected"]["repeat"]
    rows = [notes[k] for k in trial["ids"]]
    local = any(a["source"] == b["source"] and int(a["version"]) < int(b["version"])
                and [a["group"], b["group"]] == rule for a in rows for b in rows)
    decisions = dict(first=check(rows[0]["source"]), words=check(pick(rows, c["query"])), local=local)
    for name, result in decisions.items():
        errors[name][int(expected)] += result != expected
emit(fp_fn=errors, total=len(trials))
