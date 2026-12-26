"""Два независимых фактора, только для локального однописательного Journal/1."""

from collections import Counter
from time import perf_counter_ns as clock

from ..memory import Journal as Full


class _Reuse:
    """Все транзакции, записи, поиск, аудит и правила отбора остаются у Store."""

    def __init__(self, *args, **kwargs):
        self.cache_counts = Counter()
        self.cache_ns = Counter()
        self.prefix = None
        self.pending = None
        self.writing = None
        self.packets = None
        super().__init__(*args, **kwargs)

    def _read(self, conn, task_id, workspace, revision=None, *, emit=None):
        if (self.writing != task_id or revision is not None or emit is not None
                or workspace != "lab" or conn.binding or self.watch):
            return super()._read(conn, task_id, workspace, revision, emit=emit)
        # Только из BEGIN IMMEDIATE штатного checkpoint_task. Не верим номеру
        # ревизии без проверки *всех* полей каждой строки текущего снимка.
        start = clock()
        rows = list(conn.execute(
            "SELECT * FROM events WHERE workspace=? AND task_id=? ORDER BY revision",
            (workspace, task_id)))
        old, self.prefix = self.prefix, None
        if old is not None and rows == old[0]:
            state = old[1]
            kind = "reuse"
        else:
            state = super()._read(conn, task_id, workspace, revision, emit=emit)
            kind = "rebuild" if old else "build"
        self.pending = rows, state
        self.cache_counts[kind] += 1
        self.cache_ns[kind] += clock() - start
        return state

    def _append(self, conn, task, ledger, workspace, action, payload, request_key=None):
        saved = super()._append(conn, task, ledger, workspace, action, payload, request_key)
        if self.pending is not None:
            start = clock()
            row = conn.execute("SELECT * FROM events WHERE seq=?", (saved["updated_seq"],)).fetchone()
            rows, (current, _) = self.pending
            if (current is not saved or row["digest"] != saved["head"]
                    or row["revision"] != len(rows) + 1):
                raise RuntimeError("unexpected physical prefix")
            rows.append(row)
            self.cache_ns["extend"] += clock() - start
            self.cache_counts["extend"] += 1
        return saved

    def handoff(self, task_id, workspace="lab", revision=None):
        if self.packets is None or revision is None:
            return super().handoff(task_id, workspace, revision)
        # Живёт ровно один вызов _select с одной версией и средой. Ни решение,
        # ни основания не кэшируются между запросами.
        key = workspace, task_id, revision
        start = clock()
        kind = "packet_hit" if key in self.packets else "packet_build"
        if key not in self.packets:
            self.packets[key] = super().handoff(task_id, workspace, revision)
        self.cache_ns[kind] += clock() - start
        self.cache_counts[kind] += 1
        return self.packets[key]


class Optimized(Full):
    prefix_enabled = True
    packet_enabled = True

    def _store_class(self, core):
        class Prototype(_Reuse, core.Store):
            pass
        return Prototype

    def _call(self, func, *args, **kwargs):
        if not self.prefix_enabled or func.__name__ != "checkpoint_task":
            return super()._call(func, *args, **kwargs)
        store = self._store
        store.writing = args[0]
        try:
            result = super()._call(func, *args, **kwargs)
            # Штатный метод уже вернулся из _tx после commit. Ссылка на
            # изменяемую задачу не выдаётся клиенту Journal.
            store.prefix = store.pending
            return result
        finally:
            store.pending = store.writing = None

    def _select(self, request, at):
        if not self.packet_enabled:
            return super()._select(request, at)
        self._store.packets = {}
        try:
            return super()._select(request, at)
        finally:
            start = clock()
            self._store.packets = None
            self._store.cache_ns["drop_packet"] += clock() - start

    def metrics(self):
        return dict(super().metrics(), prototype_calls=dict(self._store.cache_counts),
                    prototype_ns=dict(self._store.cache_ns))

    def close(self):
        start = clock()
        self._store.prefix = None
        self._store.cache_ns["drop_prefix"] += clock() - start
        return super().close()


class Prefix(Optimized):
    packet_enabled = False


class Packet(Optimized):
    prefix_enabled = False


NATIVE = {"FULL": Full, "PREFIX": Prefix, "PACKET": Packet, "OPT": Optimized}
