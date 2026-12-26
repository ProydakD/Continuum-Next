"""Детерминированное чередование двух сеансов, не ожидание в реальном времени."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from continuum_next import ConflictError, Store


def handover(path, mode, renew, early):
    owner = Store(path, actor="writer")
    peer = Store(path, actor="reader")
    counts = Counter(reads=0, conflicts=0, calls=0)
    with patch("continuum_next.store.time.time") as clock:
        clock.return_value = 100
        task = owner.create_task("Дело", "Проверка", "Сверить")["id"]
        lease = owner.claim_task(task, expected_revision=1, lease_seconds=30)
        initial = peer.pinned_handoff(task)["task"]
        alarm = initial["lease_until"]
        if mode == "poll":
            alarm = 105
        free = lease["lease_until"]
        for now in range(101, 201):
            clock.return_value = now
            if renew and now == 110:
                lease = owner.renew_lease(task, lease["revision"], 60)
                free = lease["lease_until"]
            if now == early:
                owner.checkpoint_task(task, "Далее", "Готово", expected_revision=lease["revision"], release=True)
                free = now
                if mode in ("ring", "lost_ring"):
                    counts["calls"] += 1
                    if mode == "ring":
                        alarm = now
            if now != alarm:
                continue
            live = peer.pinned_handoff(task)["task"]
            counts["reads"] += 1
            if not live["lease_active"]:
                try:
                    acquired = peer.claim_task(task, expected_revision=live["revision"])
                except ConflictError:
                    counts["conflicts"] += 1
                else:
                    assert acquired["lease_owner"] == "reader" and now >= free
                    counts["delay"] = now - free
                    return counts
            alarm = now + 5 if mode == "poll" else live["lease_until"]
    raise AssertionError("Преемник так и не приступил")


with TemporaryDirectory() as work:
    result = {}
    for mode in ("poll", "sleep", "ring", "lost_ring"):
        totals = Counter()
        delays = {}
        for renew, early in [(False, None), (False, 101), (False, 124),
                             (True, None), (True, 119), (True, 141)]:
            label = f"{'renew' if renew else 'once'}-{early or 'expiry'}"
            counts = handover(Path(work) / f"{mode}-{label}.db", mode, renew, early)
            totals.update(counts)
            delays[label] = counts["delay"]
        result[mode] = dict(totals=totals, delays=delays)
print(json.dumps(result))
