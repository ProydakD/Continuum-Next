"""Ошибка копирования задана явно. Ledger проверяет формат, не физическое состояние."""
from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, "tests")
from test_270_planning import HYPOTHESES, choose, measurement, packet


def observe(path, ticket, copy):
    if copy and "required_outcome" in ticket:
        return ticket["required_outcome"], 0
    return ("x" if path.read_bytes() == b"1" else "y"), 1


def trial(folder, target, on, mode, copy):
    old = [measurement(h, h, hit=False) for h in HYPOTHESES if h != target]
    answer = choose(packet("now", *old), direct_confirmation=True)
    assert answer["target"] == target
    ticket = answer["ranked"][0].copy()
    if mode != "full":
        ticket.pop("required_outcome")
    if mode == "short":
        ticket["hypotheses"] = ticket["remaining_hypotheses"]
    sensor = folder / ticket["id"]
    sensor.write_bytes(bytes([ord("1") if on else ord("0")]))
    outcome, reads = observe(sensor, ticket, copy)
    entries = measurement(target, "new", hit=outcome == "x", source=sensor.name)
    entries[1].update(hypotheses=ticket["hypotheses"], experiment=ticket["id"])
    counts = Counter(reads=reads, wrong=int((outcome == "x") != on), cases=1)
    try:
        log = packet("now", *old, entries)
    except ValueError as exc:
        if "hypotheses must match" not in str(exc):
            raise
        counts["rejected"] += 1
    else:
        assert log["attempts"][-1]["outcome"] == outcome
        counts["accepted"] += 1
    return counts


metrics = {}
with TemporaryDirectory() as work:
    for mode in ("full", "blind", "short"):
        for copy in (False, True):
            total = Counter()
            for h in HYPOTHESES:
                for on in (False, True):
                    total.update(trial(Path(work), h, on, mode, copy))
            metrics[mode + ("_copy" if copy else "_read")] = total
print(json.dumps(metrics))
