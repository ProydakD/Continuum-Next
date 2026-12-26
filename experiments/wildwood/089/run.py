"""Двое часов: синтетическое смещение, настоящий исход claim."""
from collections import Counter, defaultdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from continuum_next import ConflictError, Store


def trial(path, renewed, delta):
    a, b = [Store(path, actor=name) for name in ("author", "heir")]
    with patch("continuum_next.store.time.time", return_value=100):
        key = a.create_task("Lease", "Observe", "Next")["id"]
        ticket = a.claim_task(key, expected_revision=1, lease_seconds=60)
    if renewed:
        with patch("continuum_next.store.time.time", return_value=130):
            a.renew_lease(key, 2, 60)
    now = ticket["lease_until"] + delta
    with patch("continuum_next.store.time.time", return_value=now):
        revision = b.handoff(key)["task"]["revision"]
        try:
            actual = b.claim_task(key, expected_revision=revision)["lease_owner"] == "heir"
        except ConflictError:
            actual = False
    return ticket["lease_until"], revision == ticket["revision"], now, actual


stats = defaultdict(Counter)
for renewed in (False, True):
    for delta in (-5, -3, -1, 0, 1, 3, 5):
        with TemporaryDirectory() as work:
            deadline, same, now, actual = trial(Path(work) / "lease.db", renewed, delta)
        for skew in (-5, -2, -1, 0, 1, 2, 5):
            if renewed and abs(skew) > 2:
                continue
            category = "renewed" if renewed else "bounded" if abs(skew) <= 2 else "out_of_bound"
            local = now + skew
            interval = True if local - 2 >= deadline else False if local + 2 < deadline else None
            forecasts = dict(point=local >= deadline, interval=interval, refuse=None,
                             guarded=interval if same else None)
            counts = stats[category]
            counts["cases"] += 1
            counts["claim_allowed"] += actual
            for label, forecast in forecasts.items():
                counts[label + "_coverage"] += forecast is not None
                counts[label + "_errors"] += forecast is not None and forecast != actual
print(json.dumps(stats))
