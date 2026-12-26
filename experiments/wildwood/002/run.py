"""Восстановление фаз из переходов исторического и текущего режима."""
from collections import Counter
from fractions import Fraction
from itertools import product
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from continuum_next.store import _apply, ConflictError, Ledger, Store


def step(channel, request, left, replay):
    action, actor = channel
    task = dict(status="active", lease_owner="A", lease_until=8200)
    event = dict(action=action, actor=actor, revision=3, at=8200-left, seq=3,
                 payload=dict(seconds=request), digest="unused")
    try:
        _apply(task, Ledger(), event, None, replay_store=object() if replay else None)
        return True
    except ConflictError:
        return False


def learn(channel, replay):
    width = 60
    values = [step(channel, width, left, replay) for left in range(-width, 2*width+1)]
    changes = [i-width for i in range(len(values)-1) if values[i] != values[i+1]]
    assert len(changes) <= 1
    edge = Fraction(changes[0], width) if changes else None
    return lambda left, size: values[0] if edge is None or left <= edge*size else values[-1]


def public(path, channel, request, left):
    action, name = channel
    a, b = Store(path, actor="A"), Store(path, actor=name)
    with patch("continuum_next.store.time.time", return_value=1000):
        key = a.create_task("task", "work", "go")["id"]
        a.claim_task(key, lease_seconds=7200, expected_revision=1)
    with patch("continuum_next.store.time.time", return_value=8200-left):
        method = b.claim_task if action == "claimed" else b.renew_lease
        try:
            method(key, lease_seconds=request, expected_revision=2)
            return True
        except ConflictError:
            return False


output = {}
with tempfile.TemporaryDirectory() as root:
    for channel in product(("claimed", "lease_renewed"), ("A", "B")):
        old, fresh = learn(channel, True), learn(channel, False)
        fixed = fresh(1, 60)
        counts = Counter()
        for size in (30, 121, 1800):
            for left in (-size, -1, 0, 1, size-1, size, size+1, 2*size):
                truth = step(channel, size, left, False)
                counts["trials"] += 1
                counts["old_errors"] += old(left, size) != truth
                counts["false_allow"] += old(left, size) and not truth
                counts["new_errors"] += fresh(left, size) != truth
                counts["fixed_errors"] += fixed != truth
                if size == 121 and left in (0, 1, size, size+1):
                    assert truth == public(Path(root) / "clock.db", channel, size, left)
                    counts["public_checks"] += 1
        output["/".join(channel)] = counts
print(json.dumps(output))
