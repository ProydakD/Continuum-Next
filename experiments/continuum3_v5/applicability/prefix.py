"""Материализация оплаченных фактов и холодное чтение каждого ответвления."""

from pathlib import Path
from shutil import copyfile
from time import perf_counter_ns

from ..memory import Journal as Full
from ..sql import Journal as Sql


def snapshot(path, copy):
    # После закрытия последнего клиента SQLite не должно остаться страниц WAL.
    wal = Path(f"{path}-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError(f"WAL not checkpointed: {path}")
    return copyfile(path, copy)


def append(journal, events):
    if isinstance(journal, Full):
        return journal.apply_history(events)
    return [journal.apply(event) for event in events]


def restore(directory, paid, arms):
    events = [dict(op="put", id="p" + str(i), key=h["object"], scope="prefix",
                   version="paid", conditions=h["condition"], source=h["source"],
                   source_version=h["version"], payload=h) for i, h in enumerate(paid)]
    branches, metrics = {}, {}
    for cls in (Full, Sql):
        engine = "SQL" if cls is Sql else "FULL"
        path = directory / (engine + ".db")
        start = perf_counter_ns()
        with cls(path) as book:
            receipts = append(book, events)
            if receipts != [dict(rev=i+1, repeated=False) for i in range(len(events))]:
                raise ValueError("incomplete paid prefix")
        metrics[engine + "_write"] = dict(elapsed=perf_counter_ns() - start,
                                           native=book.metrics() if cls is Full else None)
        for arm in arms:
            if (arm == "SQL") != (cls is Sql):
                continue
            start = perf_counter_ns()
            with cls(snapshot(path, directory / (arm + "-copy.db"))) as fork:
                reply = fork.query({"op": "facts"})
                if reply["rev"] != len(events) or [r["event"] for r in reply["rows"]] != events:
                    raise ValueError(f"prefix mismatch: {arm}")
                branches[arm] = [r["event"]["payload"] for r in reply["rows"]]
            metrics[arm] = dict(elapsed=perf_counter_ns() - start,
                                native=fork.metrics() if cls is Full else None)
    return branches, metrics
