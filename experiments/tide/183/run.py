import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "181"))
from run import panel, emit, db
import json
from collections import Counter

fields = ["answer", "source", "repeat"]


def judge(action, expected, mask):
    return db.execute("""
        SELECT count(*) = 0 FROM json_each(?) a JOIN json_each(?) b USING(key)
        WHERE (? & CASE a.key WHEN 'answer' THEN 1 WHEN 'source' THEN 2 ELSE 4 END)
          AND a.value IS NOT b.value
    """, (json.dumps(action), json.dumps(expected), mask)).fetchone()[0]


def rows(n):
    plan, trials = panel(n)
    cases = {x["id"]: x for x in plan["cases"]}
    for t in trials:
        c = cases[t["case"]]
        yield (c["split"], t["arm"]), t["answer"], c["expected"]


summary = json.loads(Path("artifacts/comparison-01/summary.json").read_text("utf8"))
survivors = []
stats = {}
for m in range(1, 8):
    counts = Counter()
    for group, a, b in rows(1):
        counts[group] += judge(a, b, m)
    if all(summary[s][arm]["exact"] == v for (s, arm), v in counts.items()):
        survivors.append(m)
        raw = sum(judge(a, b, m) != (a == b) for _, a, b in rows(2))
        changed = sum(judge({**b, f: not b[f] if f == "repeat" else "?"}, b, m)
                      for _, _, b in rows(2) for f in fields)
        stats[m] = [raw, changed]
emit(groups=len(counts), masks=survivors, raw_and_mutant_errors=stats)
