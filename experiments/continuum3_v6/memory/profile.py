"""Диагностический CPython-профиль FULL. Не участвует в измерительном цикле II."""

from collections import Counter
import json
import sqlite3
import sys
from time import perf_counter_ns

from . import Journal
from .control import digest
from .journal import _Book


class Stages:
    """Разбиение по самому глубокому именованному интервалу, без двойного счёта."""

    def __init__(self, store):
        self.stages = {
            store._connect.__code__: "connect",
            store._check_revision.__code__: "revision_lease",
            store._read.__code__: "read_state",
            store._append.__code__: "append",
            store.select.__code__: "select",
            store.handoff.__code__: "handoff",
            Journal._writer.__code__: "revision_lease",
            _Book.prepare.__code__: "validate",
            json.dumps.__code__: "serialize",
            json.loads.__code__: "deserialize",
        }
        self.stack = []
        self.exclusive = Counter()
        self.calls = Counter()
        self.commits = []
        self.observing = False

    def _row(self, cursor, values):
        if not self.observing:
            self.calls["rows_returned"] += 1
        return sqlite3.Row(cursor, values)

    def _writer_pragmas(self, connection):
        self.observing = True
        try:
            values = {key: connection.execute("PRAGMA " + key).fetchone()[0] for key in
                      ("journal_mode", "synchronous", "page_size", "wal_autocheckpoint")}
            self.commits.append(values)
        finally:
            self.observing = False

    def _sql(self, connection, method):
        if method in ("execute", "executemany", "executescript"):
            self.calls[method] += 1
        elif method == "commit":
            self.calls["commit"] += 1
            if connection.total_changes:
                self._writer_pragmas(connection)
                self.calls["write_commit"] += 1
        elif method == "rollback":
            self.calls["rollback"] += 1

    def __call__(self, frame, kind, value):
        name = frame.f_code.co_name
        if kind in ("c_call", "c_return", "c_exception"):
            conn = getattr(value, "__self__", None)
            if not isinstance(conn, sqlite3.Connection):
                return
            if kind == "c_call":
                self._sql(conn, value.__name__)
            if value.__name__ != "commit":
                return
            stage = "commit"
        else:
            stage = self.stages.get(frame.f_code)
            if stage == "connect" and kind == "return" and value is not None:
                if value.row_factory is not sqlite3.Row:
                    raise RuntimeError("unexpected row factory")
                value.row_factory = self._row
                self.calls["connections"] += 1
            if not stage:
                module = frame.f_globals.get("__name__")
                if module == "continuum_next.search_index" and name in ("update", "ensure_schema"):
                    stage = "search_index"
                elif module == "continuum_next.store" and name == "_apply" and frame.f_back.f_code.co_name == "_append":
                    stage = "validate"
                else:
                    return
        now = perf_counter_ns()
        if kind in ("call", "c_call"):
            self.stack.append([stage, now, 0])
        else:
            current, start, children = self.stack.pop()
            if current != stage:
                raise RuntimeError("unbalanced profile")
            elapsed = now - start
            self.exclusive[stage] += elapsed - children
            if self.stack:
                self.stack[-1][2] += elapsed


def measure(journal, method, *args, instrument=True):
    store = type(journal.store)
    before = journal.metrics()["method_ns"]
    stages = Stages(store)
    if instrument:
        if sys.getprofile():
            raise RuntimeError("profile already active")
        sys.setprofile(stages)
    try:
        start = perf_counter_ns()
        result = method(*args)
        duration = perf_counter_ns() - start
    finally:
        if instrument:
            sys.setprofile(None)
    exclusive = stages.exclusive
    exclusive["other"] = duration - sum(exclusive.values())
    if stages.stack or min(exclusive.values()) < 0:
        raise RuntimeError("overlapping clocks")
    inclusive = Counter(journal.metrics()["method_ns"]) - Counter(before)
    return result, dict(elapsed_ns=duration, exclusive_ns=dict(exclusive), store_method_ns=dict(inclusive),
                        observed=dict(stages.calls), writer_pragmas=stages.commits)


def trace(db, wheel, commands, expected, instrument):
    logs, answers, seen, segments = [], [], set(), []
    journal = Journal(db, wheel=wheel)
    try:
        for index, step in enumerate(commands, 1):
            op = step["op"]
            if op == "reopen":
                start = perf_counter_ns()
                journal.close()
                segments.append(journal.metrics())
                journal = Journal(db, wheel=wheel)
                result, cost = None, {"elapsed_ns": perf_counter_ns() - start}
            else:
                fn = journal.apply if op in ("put", "withdraw") else journal.query
                result, cost = measure(journal, fn, step, instrument=instrument)
                if digest(result) != expected[len(answers)]:
                    raise RuntimeError(f"profile changed answer at {index}")
                answers.append(result)
            entry = dict(project="open-II", case="profile", arm="FULL", step=index,
                         visible_sha256=digest(step), action=op, result=result, cost=cost, violations=[])
            if op == "select":
                token = (digest(step), result["rev"])
                entry.update(historical="at" in step, repeated=token in seen,
                             actions=dict(Counter(r["action"] for r in result.get("rows", []))))
                seen.add(token)
            logs.append(entry)
    finally:
        journal.close()
        segments.append(journal.metrics())
    writers = [p for row in logs for p in row["cost"].get("writer_pragmas", [])]
    if instrument and (len(writers) != sum(sum(s["writes"].values()) for s in segments)
                       or any(p != dict(journal_mode="wal", synchronous=2, page_size=4096,
                                       wal_autocheckpoint=1000) for p in writers)):
        raise RuntimeError(f"unexpected writer settings or count: {writers}")
    return dict(instrumented=instrument, segments=segments, answers_sha256=digest(answers),
                steps=logs, writers=len(writers))
