"""Смена сессии после первой страницы. Сверяем строки, не метаданные."""
from collections import Counter
import json
import sys

sys.path.insert(0, "tests")
from test_274_cursor import rows
from test_270_planning import choose, packet, plan
from continuum_next.ledger import canonical


def report(designs):
    current = packet("now", *[designs[i:i+25] for i in range(0, len(designs), 25)])
    page = choose(current)
    first, stamp = page["next_offset"], page["snapshot"]
    result = list(rows(page))
    while page["next_offset"] is not None:
        page = choose(current, offset=page["next_offset"], snapshot=stamp)
        result.extend(rows(page))
    return first, stamp, result


def compare(prefix, current, mode):
    sent, keep = [], 0
    if mode == "blind":
        keep = len(prefix)
    if mode == "last":
        sent = prefix[-1:]
        if current[len(prefix)-1] == sent[0]:
            keep = len(prefix)
    if mode == "recite":
        sent = prefix
        for a, b in zip(prefix, current):
            if a != b:
                break
            keep += 1
    incoming = current[keep:]
    return Counter(wrong=int(prefix[:keep] + incoming != current),
                   redisplayed=len([row for row in incoming if row in prefix]),
                   bytes=sum(len(canonical(row).encode()) for row in sent + incoming))


draft = [plan("a", id=f"p{i:03}") for i in range(175)]
cut, stamp, old = report(draft)
assert 5 < cut < len(draft) - 1
summary = {mode: Counter() for mode in ("reset", "blind", "last", "recite")}
cases = 0
indices = {row["id"]: i for i, row in enumerate(draft)}
for pos in [3, 5, cut - 1, cut, len(draft) - 1]:
    i = indices[old[pos][1]["id"]]
    for field in ("risk", "id"):
        cases += 1
        updated = draft.copy()
        updated[i] = draft[i] | {field: 2 if field == "risk" else "new"}
        _, other, current = report(updated)
        assert stamp != other
        for mode, counts in summary.items():
            counts.update(compare(old[:cut], current, mode))
print(json.dumps(dict(page_rows=cut, reports=cases, totals=summary)))
