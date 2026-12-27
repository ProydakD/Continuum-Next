import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store
from continuum_next.store import ConflictError
from collections import Counter, defaultdict
from itertools import zip_longest


def part(store, score):
    key = store.create_task("Trial", "Observe", "Continue")["id"]
    yield key
    for i, move in enumerate(score, 1):
        rev = dict(expected_revision=i)
        if move == "C":
            store.claim_task(key, **rev)
        elif move == "R":
            store.renew_lease(key, **rev)
        elif move in "PK":
            store.checkpoint_task(key, "Continue", "Measured", release=move == "P", **rev)
        elif move == "F":
            store.finish_task(key, "Done", **rev)
        elif move == "O":
            store.reopen_task(key, "Repeat", "Measure", **rev)
        else:
            raise ValueError(move)
        yield key


def record(path, scores):
    store = Store(path, actor="pilot")
    truth = []
    for group in zip_longest(*(part(store, s) for s in scores)):
        for key in group:
            if key:
                truth.append((key, store.get_task(key)["status"] == "open"))
    cursor = pages = 0
    history = defaultdict(list)
    rows = []
    while True:
        page = store.changes(after_seq=cursor, limit=3)
        pages += 1
        for e in page["events"]:
            key, label = truth[len(rows)]
            assert key == e["task_id"]
            history[key].append(e["action"])
            bits = {k: v for k, v in e["payload"].items() if type(v) is bool}
            rows.append((tuple(history[key]), bits, label))
        cursor = page["next_seq"]
        if not page["has_more"]:
            assert len(truth) == len(rows)
            return rows, pages


def fit(rows, depth, bit=None):
    counts = defaultdict(Counter)
    for history, bits, label in rows:
        counts[history[-depth:], bits.get(bit)][label] += 1
    return {k: v.most_common(1)[0][0] for k, v in counts.items()}


def misses(rows, table, depth, bit=None):
    return sum(table.get((history[-depth:], bits.get(bit))) != label for history, bits, label in rows)


def learn(rows):
    for bit in [None, *sorted({k for _, b, _ in rows for k in b})]:
        for depth in range(1, max(len(h) for h, _, _ in rows) + 1):
            table = fit(rows, depth, bit)
            if not misses(rows, table, depth, bit):
                return table, depth, bit
    return {}, 1, None


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        train, _ = record(Path(d) / "train.db", ["CPCF", "CKF", "CRFO"])
        test, pages = record(Path(d) / "test.db", ["CRPCFOCKF", "CKPCRF", "CFOCPCF", "CKKRPC"])
        table, depth, bit = learn(train)
        print(json.dumps(dict(train=len(train), pages=pages, slices=len(test), bit=bit, depth=depth,
                              errors=misses(test, table, depth, bit),
                              baseline=misses(test, fit(train, 1), 1))))
