"""Один проект = один файл Store. Одна область = одна задача и один DAG."""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
from functools import wraps
import json
import re
import sqlite3
import time

from .wheel import load_store


_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,31}")
_FIELDS = ("scope", "version", "conditions", "source", "source_version", "key")
_ACTOR = "transfer6"
_NEXT = "Continue Journal/1"


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _version(version):
    # Не путать литерал Journal/1 "git:unresolved" со служебным значением ядра.
    return "project:" + version


def _unpack(body):
    value = json.loads(body["result"])
    return value if isinstance(value, list) else [value]


def _entries(event, new):
    if event["op"] == "withdraw":
        return [dict(kind="withdraw", target="e:" + event["target"], reason=event["reason"])]
    key = event["key"]
    claim = "c:" + key
    records = []
    if new:
        records.append(dict(kind="claim", id=claim, text=key, scope=event["scope"],
                            requires=["c:" + k for k in event.get("requires", [])]))
    # У одной метки прибора могут быть разные измеряемые поля в разных областях.
    source = _json([event["scope"], key, event["source"]])
    records.append(dict(kind="evidence", id="e:" + event["id"], claim=claim, stance="supports",
                        text=_json(event["payload"]), source=source, version=event["source_version"],
                        conditions=event["conditions"], project_version=_version(event["version"])))
    return records


@dataclass
class _Task:
    task_id: str
    revision: int = 1
    lease_until: int = 0
    first: dict[str, int] = field(default_factory=dict)
    revisions: list[int] = field(default_factory=list)


@dataclass
class _Record:
    event: dict
    seq: int
    revision: int
    scope: str


@dataclass
class _Book:
    """Карта идентификаторов и исходных событий, но не решений или достижимости."""
    tasks: dict[str, _Task] = field(default_factory=dict)
    records: list[_Record] = field(default_factory=list)
    ids: dict[str, int] = field(default_factory=dict)
    withdrawn: dict[str, int] = field(default_factory=dict)
    seq: int = 0

    def repeated(self, event):
        rev = self.ids.get(event["id"])
        if rev and _json(self.records[rev-1].event) != _json(event):
            raise ValueError("id reused with different event")
        return rev

    def prepare(self, event):
        if not _NAME.fullmatch(event["id"]):
            raise ValueError("invalid event id")
        if event["op"] == "withdraw":
            target = event["target"]
            rev = self.ids.get(target)
            if not rev or self.records[rev-1].event["op"] != "put" or target in self.withdrawn:
                raise ValueError("withdraw requires an active observation")
            reason = event["reason"]
            if not 1 <= len(reason) <= 128 or reason.strip() != reason:
                raise ValueError("invalid withdrawal reason")
            return self.records[rev-1].scope, _entries(event, False)
        if event["op"] != "put" or any(not _NAME.fullmatch(event[k]) for k in _FIELDS):
            raise ValueError("invalid put")
        if len(_json(event["payload"]).encode()) > 1024:
            raise ValueError("payload too large")
        scope, key = event["scope"], event["key"]
        first = self.tasks[scope].first if scope in self.tasks else {}
        parents = event.get("requires", [])
        if (len(parents) > 8 or len(set(parents)) != len(parents)
                or any(k not in first for k in parents)):
            raise ValueError("invalid prerequisites")
        if key in first and parents != self.records[first[key]-1].event.get("requires", []):
            raise ValueError("prerequisites changed")
        return scope, _entries(event, key not in first)

    def append(self, event, scope, revision):
        task = self.tasks[scope]
        rev = len(self.records) + 1
        self.records.append(_Record(event, self.seq, revision, scope))
        self.ids[event["id"]] = rev
        task.revisions.append(rev)
        task.revision = revision
        if event["op"] == "put":
            task.first.setdefault(event["key"], rev)
        else:
            self.withdrawn[event["target"]] = rev


def _timed(method):
    @wraps(method)
    def measured(self, *args, **kwargs):
        start = time.perf_counter_ns()
        try:
            return method(self, *args, **kwargs)
        finally:
            self._elapsed += time.perf_counter_ns() - start
    return measured


class Journal:
    """Journal/1 Transfer5, адаптирован для отдельного wheel и последовательных клиентов."""

    def __init__(self, path, *, wheel=None):
        core = load_store(wheel)
        self._version = core.__version__
        self._integrity_error = core.IntegrityError
        start = time.perf_counter_ns()
        self._closed = False
        self._calls = Counter()
        self._times = Counter()
        self._writes = Counter()
        self._store = self._call(self._store_class(core), path, actor=_ACTOR, strict=True)
        # Удерживаем WAL открытым, не удерживая снимок и не читая таблицы.
        # Иначе каждое закрытие соединения Store вызывает последний checkpoint.
        self._reader = sqlite3.connect(self._store.path.as_uri() + "?mode=ro", uri=True)
        try:
            self._wal = self._reader.execute("PRAGMA journal_mode").fetchone()[0]
            self._sync = self._reader.execute("PRAGMA synchronous").fetchone()[0]
            if self._wal != "wal" or self._sync != 2:
                raise RuntimeError("FULL requires WAL and default synchronous=FULL")
            self._book = self._restore()
            self._seen = self._data_version()
        except BaseException:
            self._reader.close()
            raise
        self._elapsed = time.perf_counter_ns() - start

    def _store_class(self, core):
        return core.Store

    @property
    def store(self):
        self._require_open()
        return self._store

    def _data_version(self):
        return self._reader.execute("PRAGMA data_version").fetchone()[0]

    def _call(self, func, *args, **kwargs):
        name = func.__name__
        self._calls[name] += 1
        start = time.perf_counter_ns()
        try:
            return func(*args, **kwargs)
        finally:
            self._times[name] += time.perf_counter_ns() - start

    def metrics(self):
        """Верхние вызовы Store не перекрываются. Суммировать по всем открытиям."""
        native = sum(self._times.values())
        return dict(version=self._version, journal_mode=self._wal, default_sync=self._sync,
                    elapsed_ns=self._elapsed, store_ns=native,
                    adapter_ns=self._elapsed - native, calls=dict(self._calls),
                    method_ns=dict(self._times), writes=dict(self._writes),
                    physical_events=self._book.seq, logical_events=len(self._book.records))

    def mapping(self):
        if not self._closed:
            self._require_open()
        return [dict(id=r.event["id"], rev=i, task_id=self._book.tasks[r.scope].task_id,
                     revision=r.revision, seq=r.seq) for i, r in enumerate(self._book.records, 1)]

    def _physical(self, after=0, stop=None):
        while stop is None or after < stop:
            page = self._call(self._store.changes, after, at_seq=stop, limit=100, include_cursor=True)
            stop = page["cursor"]
            for row in page["events"]:
                if row["seq"] != after + 1 or row["actor"] != _ACTOR:
                    raise self._integrity_error("unexpected Journal/1 sequence or writer")
                after = row["seq"]
                yield row
            if not page["has_more"] and after != stop:
                raise self._integrity_error("incomplete Journal/1 prefix")

    def _restore(self):
        book = _Book()
        names = {}
        for row in self._physical():
            action, body = row["action"], row["payload"]
            task_id, revision = row["task_id"], row["revision"]
            book.seq = row["seq"]
            if action == "created":
                scope = body["title"]
                if (scope in book.tasks or task_id in names or revision != 1
                        or row["request_key"] != "t6:" + scope):
                    raise self._integrity_error("invalid Journal/1 task")
                names[task_id] = scope
                book.tasks[scope] = _Task(task_id)
                continue
            scope = names[task_id]
            task = book.tasks[scope]
            if revision != task.revision + 1:
                raise self._integrity_error("unexpected task revision")
            if action == "claimed":
                task.lease_until = row["at"] + body["seconds"]
                task.revision = revision
            elif action == "checkpointed":
                entries = []
                for event in _unpack(body):
                    expected_scope, fragment = book.prepare(event)
                    if event["id"] in book.ids or expected_scope != scope:
                        raise self._integrity_error("inconsistent Journal/1 event id or scope")
                    entries.extend(fragment)
                    book.append(event, scope, revision)
                if not entries or body["entries"] != entries or body["release"]:
                    raise self._integrity_error("Journal/1 event differs from native entries")
            else:
                raise self._integrity_error("unsupported event in Journal/1")
        return book

    def _writer(self, scope):
        book = self._book
        if scope not in book.tasks:
            created = self._call(self._store.create_task, scope, "Journal/1", _NEXT, request_key="t6:" + scope)
            book.tasks[scope] = _Task(created["id"])
            book.seq = created["updated_seq"]
            self._writes["created"] += 1
        task = book.tasks[scope]
        if task.lease_until <= time.time() + 5:
            claimed = self._call(self._store.claim_task, task.task_id, lease_seconds=7200,
                                 expected_revision=task.revision)
            task.lease_until = claimed["lease_until"]
            task.revision = claimed["revision"]
            book.seq = claimed["updated_seq"]
            self._writes["claimed"] += 1
        return task

    @_timed
    def apply(self, event):
        self._require_open()
        book = self._book
        if rev := book.repeated(event):
            return dict(rev=rev, repeated=True)
        scope, entries = book.prepare(event)
        self._checkpoint(scope, [event], entries)
        return dict(rev=len(book.records), repeated=False)

    @_timed
    def apply_history(self, events):
        """Отдельная серия вне II: малые истории с чтением после всего пакета."""
        self._require_open()
        from .history import pack

        batches, receipts = pack(events, self._book)
        for scope, rows, entries in batches:
            self._checkpoint(scope, rows, entries)
        return receipts

    def _checkpoint(self, scope, events, entries):
        raw = _json(events[0] if len(events) == 1 else events)
        task = self._writer(scope)
        saved = self._call(self._store.checkpoint_task, task.task_id, _NEXT, raw, release=False,
                           expected_revision=task.revision, entries=entries, strict=True)
        self._book.seq = saved["updated_seq"]
        for event in _unpack(saved):
            self._book.append(event, scope, saved["revision"])
        self._writes["checkpointed"] += 1
        self._seen = self._data_version()

    def _handoff(self, task, at):
        i = bisect_right(task.revisions, at)
        if not i:
            return None
        revision = self._book.records[task.revisions[i-1]-1].revision
        return self._call(self._store.handoff, task.task_id, revision=revision)

    def _history(self, request, at):
        rows = []
        for scope, task in self._book.tasks.items():
            if request.get("scope", scope) != scope:
                continue
            packet = self._handoff(task, at)
            if not packet:
                continue
            for obs in packet["evidence"]:
                rev = self._book.ids[obs["id"][2:]]
                event = self._book.records[rev-1].event
                if any(k in request and event[k] != request[k] for k in _FIELDS):
                    continue
                withdrawal = obs["withdrawal"]
                if withdrawal and request["op"] == "facts":
                    continue
                rows.append(dict(event=deepcopy(event), rev=rev,
                                 withdrawn=self._book.withdrawn[event["id"]] if withdrawal else None))
        return sorted(rows, key=lambda row: row["rev"])

    def _impact(self, request, at):
        task = self._book.tasks.get(request["scope"])
        key = "c:" + request["key"]
        packet = self._handoff(task, at) if task else None
        if not packet:
            return []
        if task.revisions[-1] <= at:
            for obs in packet["evidence"]:
                if obs["claim"] == key and not obs["withdrawal"]:
                    report = self._call(self._store.impact, obs["source"], conditions=obs["conditions"],
                                        version="t6/preview", previous_version=obs["version"],
                                        reason="Journal/1 structural impact")
                    row, = report["tasks"]
                    if row["task_id"] != task.task_id or row["revision"] != task.revision:
                        raise self._integrity_error("unexpected impact target")
                    return sorted(c["id"][2:] for c in row["claims"] if c["id"] != key)
        # У Store.impact нет исторического режима или сигнала по отозванному
        # источнику. Требуемую структуру в этих случаях даёт DAG из handoff.
        affected = {key}
        for claim in packet["claims"]:
            if any(parent in affected for parent in claim["requires"]):
                affected.add(claim["id"])
        return sorted(k[2:] for k in affected if k != key)

    def _basis(self, claims, key):
        pending, visited, revisions = [key], set(), []
        while pending:
            current = pending.pop()
            if current in visited:
                continue
            visited.add(current)
            claim = claims[current]
            pending.extend(claim.get("requires", []))
            revisions.extend(self._book.ids[e["id"][2:]] for e in claim["evidence"])
        return [dict(id=self._book.records[r-1].event["id"], rev=r) for r in sorted(revisions)]

    def _select(self, request, at):
        task = self._book.tasks.get(request["scope"])
        keys = request["keys"]
        known = [k for k in dict.fromkeys(keys) if task and task.first.get(k, at + 1) <= at]
        rows = {}
        live = None
        version, env = _version(request["version"]), request["conditions"]
        for start in range(0, len(known), 16):
            batch = ["c:" + k for k in known[start:start+16]]
            index = bisect_right(task.revisions, at)
            revision = self._book.records[task.revisions[index-1]-1].revision
            selected = self._call(self._store.select, task.task_id, batch, revision=revision,
                                  version=version, conditions=env, strict=True)
            claims = {r["id"]: r for r in selected["basis"] + selected["included"]}
            for row in selected["included"]:
                key = row["id"][2:]
                rows[key] = dict(key=key, action="use", reason=None, basis=self._basis(claims, row["id"]))
            for row in selected["excluded"]:
                # У Store причина может указывать на предка. Journal/1 сначала
                # сообщает о собственном отзыве или несовпадении контекста.
                if live is None:
                    live = {}
                    for obs in self._handoff(task, at)["evidence"]:
                        if not obs["withdrawal"]:
                            live.setdefault(obs["claim"], set()).add((obs["project_version"], obs["conditions"]))
                pairs = live.get(row["id"])
                reason = "withdrawn" if not pairs else "context" if (version, env) not in pairs else "prerequisite"
                key = row["id"][2:]
                rows[key] = dict(key=key, action="recheck", reason=reason, basis=[])
        return [rows.get(k, dict(key=k, action="exclude", reason="missing", basis=[])) for k in keys]

    @_timed
    def query(self, request):
        self._require_open()
        book = self._book
        op, head = request["op"], len(book.records)
        at = request.get("at", head)
        after = request.get("after", 0) if op == "changes" else 0
        if request.get("cursor", head) != head or not 0 <= after <= at <= head:
            return dict(rev=head, error="stale_cursor")
        if op == "changes":
            end = min(at, after + request.get("limit", 20))
            if after == end:
                return dict(rev=at, events=[], next=None)
            lo, hi = book.records[after].seq - 1, book.records[end-1].seq
            events = [e for row in self._physical(lo, hi) if row["action"] == "checkpointed"
                      for e in _unpack(row["payload"]) if after < book.ids[e["id"]] <= end]
            if len(events) != end - after:
                raise self._integrity_error("missing checkpoint")
            return dict(rev=at, events=events, next=end if end < at else None)
        if 0 < at < head and book.records[at-1].seq == book.records[at].seq:
            raise ValueError("no native snapshot inside an apply_history batch")
        if op in ("history", "facts"):
            return dict(rev=at, rows=self._history(request, at))
        if op == "impact":
            return dict(rev=at, keys=self._impact(request, at))
        if op == "select":
            return dict(rev=at, rows=self._select(request, at))
        if op == "audit":
            result = self._call(self._store.audit, diagnostics=True)
            if not result["strict"] or result["events"] != book.seq or self._restore() != book:
                raise self._integrity_error("Journal/1 audit mismatch")
            return dict(rev=head, ok=True)
        raise ValueError("unknown query")

    def _require_open(self):
        if self._closed:
            raise RuntimeError("closed Journal")
        # Между вызовами мог записать другой *последовательный* клиент.
        # Только сигнал инвалидации: сам префикс восстанавливает Store.changes.
        current = self._data_version()
        if current != self._seen:
            self._book = self._restore()
            self._seen = current

    def __enter__(self):
        self._require_open()
        return self

    def __exit__(self, *exc):
        self.close()

    @_timed
    def close(self):
        if not self._closed:
            self._closed = True
            self._reader.close()
            # Последний read-write клиент закрывает WAL штатным путём SQLite.
            self._call(self._store.changes, self._book.seq, limit=1)
