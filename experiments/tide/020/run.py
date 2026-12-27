import json
from collections import Counter, defaultdict
from pathlib import Path
from runpy import run_path

history = run_path(str(Path(__file__).parents[1] / "011/run.py"))["history"]

book, score, credits = defaultdict(list), Counter(), Counter()
blocks = [0, 0]
for i, (_, source, tests, docs) in enumerate(history()):
    events = [row for path in source for row in book[path]]
    freq = Counter(t for _, row in events for t in row)
    if i >= 25 and tests and docs and len(freq) >= 2:
        first, second = [t for t, _ in freq.most_common(2)]
        score["n"] += 1
        if first not in tests:
            score["miss"] += 1
            score["top2"] += second in tests
            for key, rows in (("direct", events), ("union", dict(events).items())):
                pool = Counter(t for _, row in rows if first not in row for t in row)
                pick = pool.most_common(1)[0][0] if pool else second
                score[key] += pick in tests
                if key == "union":
                    credits[pick] += pick in tests
                    credits[second] -= second in tests
                    blocks[int(i >= 81)] += (pick in tests) - (second in tests)
    for path in source:
        book[path].append((i, tests))

print(json.dumps(dict(score=score, delta=blocks, floor=credits.total()-max(credits.values()),
                      effects={k:v for k,v in credits.items() if v})))
