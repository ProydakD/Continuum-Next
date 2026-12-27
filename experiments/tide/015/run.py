import json
from collections import Counter, defaultdict
from pathlib import Path
from runpy import run_path

history = run_path(str(Path(__file__).parents[1] / "011/run.py"))["history"]

book, score = defaultdict(list), [Counter(), Counter()]
for i, (_, source, _, docs) in enumerate(history()):
    events = [row for path in source for row in book[path]]
    freq = Counter(doc for row in events for doc in row)
    if i >= 25 and docs and len(freq) >= 2:
        first, second = [d for d, _ in freq.most_common(2)]
        rescue = Counter(doc for row in events if first not in row for doc in row)
        option = rescue.most_common(1)[0][0] if rescue else second
        block = score[int(i >= 81)]
        block["n"] += 1
        if first not in docs:
            block["miss"] += 1
            block["top2"] += second in docs
            block["option"] += option in docs
            block["disagree"] += second != option
    for path in source:
        book[path].append(docs)

print(json.dumps({"blocks": score, "total": score[0]+score[1]}))
