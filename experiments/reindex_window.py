"""Измеряем интервал запроса блокировки, включая COMMIT и закрытие соединения, не CPU."""
import json
from pathlib import Path
from statistics import median
import tempfile
from time import perf_counter_ns
from unittest.mock import patch

from continuum_next import Store, review_scope
from .history_cost import seed


def sample(store, staged):
    start_write = None
    execute = review_scope.Connection.execute

    def timed(conn, sql, *args):
        nonlocal start_write
        if sql == "BEGIN IMMEDIATE":
            start_write = perf_counter_ns()
        return execute(conn, sql, *args)

    with patch.object(review_scope.Connection, "execute", timed):
        start = perf_counter_ns()
        report = store.rebuild_index(staged=staged)
        finish = perf_counter_ns()
    if start_write is None:
        raise ValueError("no write transaction")
    return report, {"total_ms": (finish - start) / 1e6, "write_ms": (finish - start_write) / 1e6}


def measure(tasks, revisions):
    with tempfile.TemporaryDirectory() as work:
        store = Store(Path(work) / "trial.db")
        for _ in range(tasks):
            seed(store, size=revisions)
        anchor = store.audit()
        expected = store.rebuild_index()
        scores = {"direct": [], "staged": []}
        for turn in range(6):
            for flag in (turn % 2 == 1, turn % 2 == 0):
                result, timings = sample(store, flag)
                if result != expected or store.audit() != anchor:
                    raise ValueError("different results")
                scores["staged" if flag else "direct"].append(timings)
        return {key: {k: round(median(row[k] for row in samples), 3) for k in samples[0]}
                for key, samples in scores.items()}


if __name__ == "__main__":
    print(json.dumps({f"{tasks}x{revs}": measure(tasks, revs) for tasks, revs in [(1, 120), (40, 3)]}))
