import json
from collections import Counter, defaultdict
from pathlib import Path
from runpy import run_path

history = run_path(str(Path(__file__).parents[1] / "011/run.py"))["history"]

def votes(keys, omit=None):
    return Counter(t for key in keys for row in book[key] if omit not in row for t in row)


book, score = defaultdict(list), Counter()
for i, (_, source, tests, docs) in enumerate(history()):
    freq = votes(source)
    if i >= 25 and tests and docs and len(freq) >= 2:
        first, second = [t for t, _ in freq.most_common(2)]
        score["n"] += 1
        if first not in tests:
            score["miss"] += 1
            score["top2"] += second in tests
            for key, pool in (("transfer", votes(docs, first)), ("direct", votes(source, first)),
                              ("docs", votes(docs))):
                pool.pop(first, None)
                score[key+"_fallback"] += not pool
                pick = pool.most_common(1)[0][0] if pool else second
                score[key] += pick in tests
    for path in source + docs:
        book[path].append(tests)
print(json.dumps(score))
