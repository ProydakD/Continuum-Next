import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store
from continuum_next.store import ConflictError
from unittest.mock import patch


def play(store, duration, request, method):
    key = store.create_task("Trial", "Observe", "Continue")["id"]
    store.claim_task(key, lease_seconds=duration, expected_revision=1)
    if method == "clamp":
        request = max(duration, request)
    invoke = store.renew_lease if method == "renew" else store.claim_task
    try:
        invoke(key, lease_seconds=request, expected_revision=2)
    except ConflictError:
        return None, None
    t = store.get_task(key)
    action = store.changes(task_id=key)["events"][-1]["action"]
    return (t["lease_until"] - 1800000000, t["lease_owner"], t["revision"], t["status"]), action


if __name__ == "__main__":
    with TemporaryDirectory() as d, patch("continuum_next.store.time.time", return_value=1800000000):
        s = Store(Path(d) / "trial.db", actor="writer")
        train = [(play(s, 100, q, "claim"), play(s, 100, q, "renew")) for q in (100, 200)]
        matches = sum(a[0] == b[0] for a, b in train)
        scores = dict.fromkeys(["claim", "clamp", "renew"], 0)
        if matches == len(train):
            for duration, request in [(90, 30), (700, 500), (1300, 1299)]:
                for name in scores:
                    state, _ = play(s, duration, request, name)
                    scores[name] += state == (duration, "writer", 3, "active")
        print(json.dumps(dict(train_state=matches, train_event=sum(a[1] == b[1] for a, b in train),
                              heldout=scores)))
