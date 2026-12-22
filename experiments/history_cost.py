"""Стоимость постраничного чтения одной цепочки в декодированиях, не в миллисекундах."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from continuum_next import Store
from continuum_next.ledger import canonical


def seed(store, size=120):
    key = store.create_task("Sequence", "Verify", "Test")["id"]
    store.claim_task(key, expected_revision=1)
    for rev in range(2, size):
        store.renew_lease(key, expected_revision=rev)
    return key


def pages(store, task, limit):
    rows = []
    calls = 0
    cursor = None
    with patch.object(store, "_decode", wraps=store._decode) as decode:
        while True:
            page = store.changes(rows[-1]["seq"] if rows else 0, task_id=task, at_seq=cursor,
                                 limit=limit, include_cursor=True)
            cursor = page["cursor"]
            rows.extend(page["events"])
            calls += 1
            if not page["has_more"]:
                break
        counts = dict(calls=calls, events=len(rows), decodes=decode.call_count)
    return rows, counts


def measure():
    with tempfile.TemporaryDirectory() as work:
        store = Store(Path(work) / "journal.db")
        key = seed(store)
        before = store.audit()
        reference, basic = pages(store, None, 4)
        counts = {"workspace": basic}
        for size in (4, 20, 100):
            events, counts[f"task_{size}"] = pages(store, key, size)
            if reference != events:
                raise ValueError("different results")
        destination = Path(work) / "history.jsonl"
        with patch.object(store, "_decode", wraps=store._decode) as decode:
            receipt = store.export_history(key, destination)
            counts["export"] = dict(calls=1, events=receipt["revision"], decodes=decode.call_count)
        expected = b"".join((canonical(row) + "\n").encode() for row in reference)
        if (destination.read_bytes() != expected or receipt["sha256"] != sha256(expected).hexdigest()
                or receipt["bytes"] != len(expected) or receipt["revision"] != len(reference)
                or receipt["head"] != reference[-1]["digest"]):
            raise ValueError("history file differs from reference")
        if before != store.audit():
            raise ValueError("audit changed")
        return counts


if __name__ == "__main__":
    print(json.dumps(measure(), sort_keys=True))
