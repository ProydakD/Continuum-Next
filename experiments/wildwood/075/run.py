"""Отбор рефлексов по целостности, не по коду ошибки или списку строк."""
from collections import Counter
from itertools import product
import json
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))
from test_274_cursor import rows
from test_270_planning import choose, packet, measurement, plan


def episode(program, changes, donors=0, limit=3200, size=17):
    move, on_stale = program
    cursor = stride = version = 0
    stamp = None
    draft = []
    past = [packet("past", *(measurement("b", str(n)) for n in range(donors)))] if donors else []
    for step in range(24):
        version += step in changes
        designs = [plan("a", id=f"trial-{version}-{i}") for i in range(size)]
        task = packet("now", designs)
        options = dict(compare_history=bool(past))
        try:
            with patch("continuum_next.planning_report._LIMIT", limit):
                page = choose(task, *past, **options, offset=cursor, snapshot=stamp)
        except ValueError as exc:
            if "snapshot changed" not in str(exc):
                if "offset exceeds" in str(exc):
                    return "overshoot"
                raise
            if on_stale == "retry":
                continue
            if on_stale == "forget":
                draft.clear()
            stamp, cursor = None, 0
            continue
        draft.extend(rows(page))
        if page["next_offset"] is None:
            with patch("continuum_next.planning_report._LIMIT", 10 ** 7):
                truth = list(rows(choose(task, *past, **options)))
            return "exact" if draft == truth else "mixed"
        stamp = page["snapshot"]
        stride = stride or page["next_offset"]
        cursor = dict(signal=page["next_offset"], stride=cursor + stride,
                      repeat=cursor)[move]
    return "timeout"


programs = list(product(("stride", "signal", "repeat"), ("retry", "append", "forget")))
survivors = [p for p in programs if episode(p, ()) == episode(p, (1,)) == "exact"]
suite = list(product([(), (1,), (1, 3)], [6, 12], [4100, 6500]))


def test(p):
    return dict(Counter(episode(p, events, donors, limit, 32) for events, donors, limit in suite))


print(json.dumps(dict(initial=len(programs), survivors={"/".join(p): test(p) for p in survivors},
                      baseline=test(("stride", "retry")),
                      unstable={"/".join(p): episode(p, range(1, 24)) for p in survivors})))
