import json
from collections import Counter, defaultdict
from subprocess import check_output


def history():
    stream = check_output(["git", "log", "--reverse", "--topo-order", "--no-merges",
                           "--no-renames", "--format=@%H", "--name-only", "3013054",
                           "--", "continuum_next", "tests", "docs"], encoding="utf-8")
    for record in stream.split("@")[1:]:
        sha, *paths = record.splitlines()
        source, tests, docs = [sorted(p for p in paths if p.startswith(root))
                              for root in ("continuum_next/", "tests/test_", "docs/")]
        if source:
            yield sha[:8], source, tests, docs


def forecast():
    book = defaultdict(Counter)
    last = defaultdict(list)
    won, lost, score = Counter(), Counter(), Counter()
    for i, (_, source, tests, _) in enumerate(history()):
        if not tests:
            continue
        pools = {k: Counter() for k in ("freq", "last", "mutual")}
        tips = {}
        for path in source:
            if book[path]:
                tip = book[path].most_common(1)[0][0]
                tips[path] = tip
                pools["freq"].update(book[path])
                pools["last"].update(last[path])
                pools["mutual"][tip] += (1 + won[path]) / (2 + won[path] + lost[path])
        if i >= 25 and tips:
            score["n"] += 1
            for key, pool in pools.items():
                score[key] += pool.most_common(1)[0][0] in tests
        for path, tip in tips.items():
            (won if tip in tests else lost)[path] += 1
        for path in source:
            book[path].update(tests)
            last[path] = tests
    return score


if __name__ == "__main__":
    print(json.dumps(forecast()))
