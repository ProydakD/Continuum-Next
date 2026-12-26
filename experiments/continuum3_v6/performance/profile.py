"""Только отдельный дочерний процесс диагностики. Не используется в оценках T и P."""

from collections import Counter
from functools import wraps
from importlib import import_module
from time import perf_counter_ns as clock

from ..memory import journal as adapter
from .prototype import _Reuse


class Probe:
    """Часы самого глубокого активного таймера плюс счётчики фактических запросов."""

    def __init__(self, core):
        self.reset()
        self.policies = Counter()
        store = import_module("continuum_next.store")
        ledger = import_module("continuum_next.ledger")
        for module, name, category in (
            (core.Store, "_read", "state"),
            (_Reuse, "_read", "state"),
            (core.Store, "_append", "transition"),
            (_Reuse, "_append", "transition"),
            (store, "_apply", "validate"),
            (store, "_digest", "serialization"),
            (ledger, "canonical", "serialization"),
            (store, "canonical", "serialization"),
            (adapter, "_json", "serialization"),
            (adapter._Book, "prepare", "prepare"),
            (store.search_index, "ensure_schema", "index"),
            (store.search_index, "update", "index"),
            (adapter.Journal, "_writer", "revision_lease"),
            (core.Store, "select", "native_selection"),
            (adapter.Journal, "_handoff", "reason_handoff"),
        ):
            setattr(module, name, self.wrap(getattr(module, name), category))

        create = core.Store._connect

        def connect(obj, **kwargs):
            conn = create(obj, **kwargs)
            policy = tuple(conn.execute("PRAGMA " + q).fetchone()[0] for q in (
                "journal_mode", "synchronous", "page_size", "wal_autocheckpoint"))
            if not kwargs.get("create"):
                self.policies[str(policy)] += 1
                if policy != ("wal", 2, 4096, 1000):
                    conn.close()
                    raise RuntimeError("unexpected actual Store connection policy")
            original_row = conn.row_factory

            def row(cursor, values):
                self.rows += 1
                return original_row(cursor, values)

            conn.row_factory = row
            conn.set_trace_callback(self.sql)
            conn.commit = self.wrap(conn.commit, "commit")
            return conn

        core.Store._connect = self.wrap(connect, "open")
        previous = adapter.Journal._data_version

        def version(obj):
            obj._reader.set_trace_callback(self.sql)
            self.rows += 1
            return previous(obj)

        adapter.Journal._data_version = self.wrap(version, "data_version")

    def sql(self, stmt):
        self.statements += 1

    def reset(self):
        self.frames = []
        self.rows = self.statements = 0
        self.exclusive = Counter()
        self.calls = Counter()
        self.inclusive = Counter()

    def wrap(self, func, category):
        @wraps(func)
        def timed(*args, **kwargs):
            frame = [clock(), 0]
            self.frames.append(frame)
            try:
                return func(*args, **kwargs)
            finally:
                start, children = self.frames.pop()
                elapsed = clock() - start
                if self.frames:
                    self.frames[-1][1] += elapsed
                self.exclusive[category] += elapsed - children
                self.inclusive[category] += elapsed
                self.calls[category] += 1
        return timed

    def snapshot(self):
        # После последней операции сегмента close тоже заходит в Store.
        # Снимок не должен измениться задним числом при закрытии журнала.
        return dict(calls=dict(self.calls), exclusive_ns=dict(self.exclusive), inclusive_ns=dict(self.inclusive),
                    rows=self.rows, statements=self.statements, connection_policies=dict(self.policies))
