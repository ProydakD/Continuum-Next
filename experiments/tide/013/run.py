import json
from collections import Counter, defaultdict
from pathlib import Path
from runpy import run_path

history = run_path(str(Path(__file__).parents[1] / "011/run.py"))["history"]

book, errors = defaultdict(Counter), Counter()
n = changes = 0


def odds(key):
    return (book[key][True]+1)/(book[key][False]+1)


for i, (_, source, tests, docs) in enumerate(history()):
    size, checks = ("files", min(2, len(source))), ("tests", min(2, len(tests)))
    changed = bool(docs)
    if i >= 25:
        n += 1
        changes += changed
        bids = {"general": odds(None), "source": odds(size), "tests": odds(checks),
                "joint": odds(size)*odds(checks)/odds(None)}
        for key, bid in bids.items():
            errors[key] += (bid/(1+bid)-changed)**2
    for key in (None, size, checks):
        book[key][changed] += 1

print(json.dumps(dict(n=n, changed=changes, brier={k: round(v/n, 5) for k, v in errors.items()})))
