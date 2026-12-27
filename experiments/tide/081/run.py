from collections import Counter
import json
import re
import subprocess


def events():
    log = subprocess.check_output([
        "git", "log", "--reverse", "--topo-order", "--no-merges",
        "--no-renames", "--name-only", "--format=@@%h %s",
        "30130542195075236973af375968b5cc1ff6d5e9", "--", "continuum_next", "tests"
    ]).decode("utf-8")
    rows = []
    for block in log.split("@@")[1:]:
        head, *files = block.splitlines()
        match = re.match(r"\w+ (\w+)\(([^)]+)\)", head)
        src = sorted(f for f in files if f.startswith("continuum_next/") and f.endswith(".py"))
        tests = sorted(f for f in files if f.startswith("tests/test") and f.endswith(".py"))
        if match and src and tests:
            kind, scope = match.groups()
            rows.append((scope, src, tests, kind))
    return rows


def rank(votes):
    return sorted(votes, key=lambda x: (-votes[x], x))


def lanes(history, scope, src):
    topic, file, count = Counter(), Counter(), Counter()
    clocks = Counter()
    for s, files, tests, _ in reversed(history):
        for key in [scope] * (s == scope) + sorted(set(src).intersection(files)):
            clocks[key] += 1
            for t in tests:
                (topic if key == scope else file)[t] += 1 / clocks[key]
                count[t] += key != scope
    return topic, file, +count


if __name__ == "__main__":
    rows = events()
    result = {"total": len(rows)}
    for i in range(len(rows)//3, len(rows)):
        scope, src, tests, _ = rows[i]
        a, b, c = lanes(rows[:i], scope, src)
        for group in ["all"] + (["new"] if not a else []):
            hits = result.setdefault(group, Counter())
            hits["n"] += 1
            for key, votes in dict(topic=a, file=b, count=c, both=a+b).items():
                hits[key] += bool(votes) and rank(votes)[0] in tests
    print(json.dumps(result))
