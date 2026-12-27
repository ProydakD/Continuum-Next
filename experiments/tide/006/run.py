import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store
from continuum_next.store import ConflictError
from unittest.mock import patch


def measure(store, length, delay, request):
    now = 1800000000
    with patch("continuum_next.store.time.time", return_value=now):
        key = store.create_task("Trial", "Observe", "Continue")["id"]
        store.claim_task(key, lease_seconds=length, expected_revision=1)
    with patch("continuum_next.store.time.time", return_value=now + delay):
        remaining = store.get_task(key)["lease_until"] - (now + delay)
        try:
            store.claim_task(key, lease_seconds=request, expected_revision=2)
            result = True
        except ConflictError:
            result = False
        return remaining, request, result


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        store = Store(Path(d) / "trial.db", actor="writer")
        train = [measure(store, n, 0, n+i) for n in (100, 500) for i in (-1, 0, 1)]
        offset = min(q-r for r, q, success in train if success)
        longest = max(q for _, q, _ in train)
        test = [measure(store, n, delay, n-delay+i)
                for n, delay in [(90, 60), (660, 160), (1200, 60), (100, 30)]
                for i in (-1, 0, 1) if n-delay+i >= 30]
        print(json.dumps(dict(n=len(test), offset=offset, seat=sum(y for _, _, y in test),
                              longest_threshold=sum((q >= longest) == y for _, q, y in test),
                              edge=sum((q-r >= offset) == y for r, q, y in test))))
