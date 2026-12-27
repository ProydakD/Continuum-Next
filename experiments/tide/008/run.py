import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store
from continuum_next.store import ConflictError
from collections import Counter


def performance(store, score):
    key = store.create_task("Trial", "Observe", "Continue")["id"]
    for i, move in enumerate(score, 1):
        revision = dict(expected_revision=i)
        if move == "C":
            store.claim_task(key, **revision)
        elif move == "R":
            store.renew_lease(key, **revision)
        elif move in "PK":
            store.checkpoint_task(key, "Continue", "Measured", release=move == "P", **revision)
        elif move == "F":
            store.finish_task(key, "Done", **revision)
        elif move == "O":
            store.reopen_task(key, "Repeat", "Measure", **revision)
        else:
            raise ValueError(move)
    return [e["action"] for e in store.changes(task_id=key)["events"]]


def windows(rows):
    return [(a, b, c) for row in rows for a, b, c in zip(row, row[1:], row[2:])]


def guess(train, left, right=None):
    counts = Counter(b for a, b, c in train if a == left and (not right or c == right))
    return counts.most_common(1)[0][0] if counts else None


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        store = Store(Path(d) / "trial.db", actor="writer")
        train = windows([performance(store, score) for score in ["CPCF", "CRF", "CFOCF", "CKF"]])
        test = windows([performance(store, score) for score in ["CRPCFOCKF", "CKPCrF".upper(), "CFOCPCF"]])
        print(json.dumps(dict(n=len(test), left=sum(guess(train, a) == b for a, b, c in test),
                              bridge=sum((guess(train, a, c) or guess(train, a)) == b for a, b, c in test),
                              unseen=sum(guess(train, a, c) is None for a, b, c in test))))
