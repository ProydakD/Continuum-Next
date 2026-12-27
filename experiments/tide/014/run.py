import json
from collections import Counter, defaultdict
from pathlib import Path
from runpy import run_path

history = run_path(str(Path(__file__).parents[1] / "011/run.py"))["history"]

book, events, public, last = defaultdict(Counter), Counter(), Counter(), {}
score = Counter()
for i, (_, source, _, docs) in enumerate(history()):
    excluded = public.most_common(1)[0][0] if public else None
    bids, freq = {}, Counter()
    for path in source:
        for doc, count in book[path].items():
            if doc == excluded:
                continue
            edge = count/events[path] - public[doc]/i
            bids[doc] = max(bids.get(doc, -1), edge)
            freq[doc] += count
    if i >= 25 and bids and set(docs)-{excluded}:
        score["n"] += 1
        for key, values in (("lift", bids), ("freq", freq), ("recent", last)):
            score[key] += max(bids, key=values.get) in docs
    for path in source:
        book[path].update(docs)
        events[path] += 1
    public.update(docs)
    last.update(dict.fromkeys(docs, i))
print(json.dumps(score))
