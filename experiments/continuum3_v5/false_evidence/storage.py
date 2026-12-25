"""Независимые одноразовые файлы. Журнал хранит факты, а не решения."""

from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from .ledger import digest, require, sibling


def put(identifier, key, payload, source, requires=(), version="v1"):
    return dict(op="put", id=identifier, key=key, source=source, source_version="r1",
                scope="II", version=version, conditions="lab", payload=payload,
                requires=list(requires))


def observations(history):
    groups = defaultdict(list)
    for position, row in enumerate(history):
        groups[row["origin"], row["part"], row["bit"], row["active"]].append([position, row["id"]])
    for i, ((origin, part, bit, active), copies) in enumerate(groups.items()):
        yield put(f"r{i}", f"fact{i}", dict(part=part, bit=bit, copies=copies), origin,
                  version="v1" if active else "v0")


def restore(snapshot):
    records = {}
    for row in snapshot["rows"]:
        require(row["withdrawn"] is None, "unexpected withdrawal")
        event = row["event"]
        payload = event["payload"]
        for i, identifier in payload["copies"]:
            require(i not in records, "duplicate position")
            records[i] = dict(id=identifier, origin=event["source"], bit=payload["bit"],
                              active=event["version"] == "v1", part=payload["part"])
    return [records[i] for i in range(len(records))]


def transfer(history, backend, root):
    journal = sibling(backend).Journal
    events = list(observations(history))
    start = perf_counter_ns()
    with TemporaryDirectory(dir=root) as work:
        with journal(Path(work) / "trial.sqlite") as db:
            if backend == "memory":
                receipts = db.apply_history(events)
            else:
                receipts = [db.apply(event) for event in events]
            snapshot = db.query({"op": "history"})
        elapsed = perf_counter_ns() - start
        metrics = db.metrics() if backend == "memory" else {}
    require(receipts == [dict(rev=i+1, repeated=False) for i in range(len(events))], "write receipt")
    require(snapshot["rev"] == len(events), "unexpected snapshot")
    restored = restore(snapshot)
    require(restored == history, "history changed during transfer")
    return restored, dict(elapsed_ns=elapsed, metrics=metrics, rev=snapshot["rev"],
                          input_sha256=digest(events), history_sha256=digest(restored))
