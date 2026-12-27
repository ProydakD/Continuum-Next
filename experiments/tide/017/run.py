import json
from collections import Counter, defaultdict
from pathlib import Path
from runpy import run_path

history = run_path(str(Path(__file__).parents[1] / "011/run.py"))["history"]

def tasks():
    book = defaultdict(list)
    for i, (sha, source, _, docs) in enumerate(history()):
        events = [row for path in source for row in book[path]]
        freq = Counter(doc for _, row in events for doc in row)
        if i >= 25 and docs and len(freq) >= 2:
            first, second = [d for d, _ in freq.most_common(2)]
            rescue = Counter(doc for _, row in events if first not in row for doc in row)
            option = rescue.most_common(1)[0][0] if rescue else second
            yield sha, docs, events, freq, first, second, option
        for path in source:
            book[path].append((i, docs))


def recent(events, first, fallback, skip):
    return next((d for _, row in sorted(events, reverse=True)
                 if not skip or first not in row for d in row if d != first), fallback)


if __name__ == "__main__":
    score = Counter()
    for _, docs, events, _, first, second, option in tasks():
        score["n"] += 1
        if first not in docs:
            score["miss"] += 1
            score["insurance"] += option in docs
            score["latest"] += recent(events, first, second, False) in docs
            score["sale"] += recent(events, first, second, True) in docs
    print(json.dumps(score))
