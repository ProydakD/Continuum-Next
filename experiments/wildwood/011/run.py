"""Определить фазу следующей правки без доступа к именам и содержимому."""
from collections import Counter
import json
import subprocess

BASE = "e80a19d45e7eb390ac9c3c0a2fac820bc17e980e"


def git(*args):
    return subprocess.check_output(["git", *args], encoding="utf-8")


def events(*paths):
    raw = git("log", "--first-parent", "--reverse", "--no-renames",
              "--format=:%H", "--name-only", BASE, "--", *paths)
    for record in raw.split(":")[1:]:
        revision, *names = record.splitlines()
        yield revision, {name for name in names if name}


def phase(paths):
    for prefix, symbol in [("continuum_next/", "C"), ("tests/", "T"), ("experiments/", "E")]:
        if any(path.startswith(prefix) for path in paths):
            return symbol
    return "O"


def mode(values):
    return Counter(values[::-1]).most_common(1)[0][0]


def predict(history):
    successors = [right for left, right in zip(history, history[1:]) if left == history[-1]]
    for size in reversed(range(1, len(history))):
        start = history[:-1].rfind(history[-size:])
        if start >= 0:
            echo = history[start + size]
            break
    else:
        size, echo = 0, history[-1]
    return {"echo": echo, "mode": mode(history), "last": history[-1],
            "markov": mode(successors or history)}, size


history = ""
scores = []
for revision, names in events():
    if len(history) >= 8:
        predictions, length = predict(history)
        scores.append((length, {k: int(v == phase(names)) for k, v in predictions.items()}))
    history += phase(names)


def hits(rows):
    return {key: sum(row[key] for _, row in rows) for key in rows[0][1]}


print(json.dumps({"history": history, "n": len(scores), "all": hits(scores),
                  "last8": hits(scores[-8:]), "lengths": [n for n, _ in scores]}))
