import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "181"))
from run import panel, emit, db


def prefixes(n, budgets):
    plan, trials = panel(n)
    notes = {x["id"]: x["text"] for x in plan["notes"]}
    for trial in trials:
        text = ""
        for key in trial["ids"]:
            text += notes[key] + "\n"
            for budget in budgets:
                ok, = db.execute("SELECT length(CAST(? AS blob)) <= ?", (text, budget)).fetchone()
                yield text, budget, ok


def misses(rows, encoding):
    return sum((len(s.encode(encoding) if encoding else s) <= b) != ok for s, b, ok in rows)


train = list(prefixes(1, (512,)))
test = list(prefixes(2, (256, 512, 768)))
encodings = ["", "utf-8", "utf-16-le"]
emit(train=len(train), test=len(test), train_errors=[misses(train, k) for k in encodings],
     test_errors=[misses(test, k) for k in encodings],
     fits=[k for k in encodings if not misses(train, k)],
     double_errors=sum((len(s)*2 <= b) != ok for s, b, ok in test))
