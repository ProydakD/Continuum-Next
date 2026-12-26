"""Наследование элементарного движения редактора из другого файла."""
from collections import Counter, defaultdict
import io
import json
import subprocess
import tokenize

BASE = "e80a19d45e7eb390ac9c3c0a2fac820bc17e980e"


def git(*args):
    return subprocess.check_output(["git", *args], encoding="utf-8")


def graph():
    parents, generations, ancestors = {}, {}, {}
    for line in git("rev-list", "--topo-order", "--reverse", "--parents", BASE).splitlines():
        rev, *previous = line.split()
        parents[rev] = previous
        generations[rev] = 1 + max((generations[p] for p in previous), default=0)
        ancestors[rev] = set(previous).union(*(ancestors[p] for p in previous))
    order = sorted(parents, key=lambda rev: (generations[rev], rev))
    return order, parents, ancestors


def patches():
    raw = git("log", "--no-merges", "--no-renames", "--no-color", "--no-ext-diff",
              "--no-textconv", "--diff-algorithm=myers", "--no-indent-heuristic",
              "--format=REVISION%H", "-U0", "-p", BASE, "--", "continuum_next", "tests")
    revision = path = None
    hunk = []
    for line in raw.splitlines() + ["REVISION"]:
        if line.startswith(("REVISION", "diff --git ", "@@ ")):
            if hunk and path.endswith(".py"):
                yield revision, path, hunk
            hunk = []
            if line.startswith("REVISION"):
                revision = line[8:]
            elif line.startswith("diff --git "):
                path = line.split()[2][2:]
            else:
                hunk.append(line)
        elif hunk and line.startswith(("+", "-")):
            hunk.append(line)


def names(line):
    tokens = tokenize.generate_tokens(io.StringIO(line).readline)
    try:
        for t in tokens:
            if t.type == tokenize.NAME:
                yield t.string, t.start[1], t.end[1]
    except (tokenize.TokenError, IndentationError):
        return  # Незамкнутые многострочные конструкции.


def operation(left, right):
    right_spans = {(start, end): name for name, start, end in names(right)}
    for old, start, end in names(left):
        new = right_spans.get((start, end + len(right) - len(left)))
        if new and new != old and left[:start] + new + left[end:] == right:
            return old, new
    return None


def forecast(path, line, history):
    spans = {}
    for name, start, end in names(line):
        spans.setdefault(name, (start, end))
    result, popularity = {}, Counter()
    for other, left, right, edit in reversed(history):
        if path == other:
            continue
        if left == line:
            result.setdefault("literal", right)
        if edit and edit[0] in spans:
            start, end = spans[edit[0]]
            prediction = line[:start] + edit[1] + line[end:]
            result.setdefault("recent", prediction)
            popularity[prediction] += 1
    if popularity:
        result["frequency"] = popularity.most_common(1)[0][0]
    return result


order, parents, ancestors = graph()
events = defaultdict(list)
for rev, path, hunk in patches():
    if len(hunk) == 3 and hunk[1].startswith("-") and hunk[2].startswith("+"):
        left, right = (line[1:].strip() for line in hunk[1:])
        events[rev].append((path, left, right, operation(left, right)))
guesses, hits = Counter(), Counter()
samples = commits = 0
for rev in order:
    if rev not in events:
        continue
    past = [r for r in order if r in ancestors[rev] and r in events]
    if len(past) < 20:
        continue
    commits += 1
    history = [row for r in past for row in events[r]]
    for path, left, right, _ in events[rev]:
        samples += 1
        for key, prediction in forecast(path, left, history).items():
            guesses[key] += 1
            hits[key] += prediction == right
print(json.dumps({"events": len(events), "commits": commits, "samples": samples,
                  "forecasts": guesses, "exact": hits}))
