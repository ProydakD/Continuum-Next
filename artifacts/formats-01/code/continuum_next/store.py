"""Локальная координация Continuum. Единственное состояние — журнал публичных событий."""
from __future__ import annotations

from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from typing import Any, Iterator
import json
import sqlite3
import time
import uuid

from .ledger import Ledger, canonical, identifier, references, require_text


DEFAULT_DB = Path(".continuum-next") / "state.sqlite3"
APPLICATION = 0x434E5854  # CNXT
SCHEMA = 1
EMPTY_HEAD = "0" * 64


class ConflictError(RuntimeError):
    """A revision or lease conflict. Caller must re-read before retrying."""


class IntegrityError(RuntimeError):
    """Запись/снимок не прошли проверку. Публикация запрещена."""


def _digest(event: dict) -> str:
    return sha256(canonical(event).encode()).hexdigest()


def _apply(task: dict, ledger: Ledger, event: dict) -> None:
    """Один интерпретатор для записи и восстановления, без зависимости от текущего времени."""
    action, body = event["action"], event["payload"]
    actor, now, revision = event["actor"], event["at"], event["revision"]
    if not task:
        if action != "created":
            raise ValueError("missing creation event")
        task.update(id=event["task_id"], workspace=event["workspace"], created_at=now,
                    status="open", lease_owner=None, lease_until=None, result="", conclusions=[], **body)
    elif action == "reopened":
        if task["status"] != "done":
            raise ConflictError("only a finished task may be reopened")
        task.update(status="open", result="", conclusions=[], next_step=body["next_step"])
    elif task["status"] == "done":
        raise ConflictError("completed task; reopen explicitly with a reason")
    elif action == "claimed":
        if task["lease_owner"] and task["lease_owner"] != actor and task["lease_until"] > now:
            raise ConflictError(f"task leased until epoch {task['lease_until']}")
        task.update(status="active", lease_owner=actor, lease_until=now + body["seconds"])
    else:
        if task["lease_owner"] != actor or (task["lease_until"] or 0) <= now:
            raise ConflictError("task must have a live lease owned by this actor")
        if action == "lease_renewed":
            task["lease_until"] = max(task["lease_until"], now + body["seconds"])
        elif action == "source_checked":
            ledger.publish([body["check"]], actor, revision)
        elif action in ("checkpointed", "completed"):
            ledger.publish(body["entries"], actor, revision)
            done = action == "completed"
            if done:
                claims = ledger.assess()
                conclusions = references(body["conclusions"], claims)
                blocked = [key for key in conclusions if claims[key]["state"] != "supported"]
                if blocked:
                    raise ConflictError("unresolved conclusions: " + ", ".join(blocked))
                task.update(status="done", next_step="", conclusions=conclusions)
            else:
                task.update(status="open" if body["release"] else "active", next_step=body["next_step"])
            task["result"] = body["result"]
            if done or body["release"]:
                task.update(lease_owner=None, lease_until=None)
        else:
            raise ValueError("unknown event action")
    task.update(revision=revision, updated_seq=event["seq"], head=event["digest"])


class Store:
    def __init__(self, db_path: str | Path = DEFAULT_DB, *, actor: str | None = None,
                 scope: str | None = None):
        self.path = Path(db_path).expanduser().resolve()
        self.actor = require_text(actor if actor is not None else f"instance:{uuid.uuid4().hex[:12]}",
                                  "actor", 128)
        self.scope = require_text(scope, "scope", 128) if scope is not None else None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=12.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    def _initialize(self) -> None:
        # При первой смене journal_mode два клиента могут одновременно держать
        # SHARED. SQLite возвращает BUSY до истечения busy_timeout, чтобы не
        # ждать взаимной блокировки. Повторяем только открытие, не запись событий.
        deadline = time.monotonic() + 12
        while True:
            try:
                self._open_schema()
                return
            except sqlite3.OperationalError as exc:
                code = getattr(exc, "sqlite_errorcode", 0) & 255
                if code != sqlite3.SQLITE_BUSY or time.monotonic() >= deadline:
                    raise
                time.sleep(0.025)

    def _open_schema(self) -> None:
        with closing(self._connect()) as conn:
            # Маркер приложения, версия и наличие таблиц должны принадлежать
            # одному снимку, даже если соседний процесс только создаёт файл.
            conn.execute("BEGIN")
            app = conn.execute("PRAGMA application_id").fetchone()[0]
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if (app, version) == (APPLICATION, SCHEMA):
                return
            if app or version or conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                raise IntegrityError("not a Continuum Next database or unsupported version")
            conn.commit()
            if conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise IntegrityError("could not enable SQLite WAL")
            conn.executescript(f"""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY,
                    workspace TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    actor TEXT NOT NULL,
                    at INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    request_key TEXT,
                    payload TEXT NOT NULL,
                    previous TEXT NOT NULL,
                    digest TEXT NOT NULL,
                    UNIQUE(workspace, task_id, revision),
                    UNIQUE(workspace, request_key)
                );
                CREATE INDEX IF NOT EXISTS events_by_workspace ON events(workspace, seq);
                CREATE TRIGGER IF NOT EXISTS events_no_update
                    BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT, 'immutable event'); END;
                CREATE TRIGGER IF NOT EXISTS events_no_delete
                    BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT, 'immutable event'); END;
                PRAGMA application_id={APPLICATION};
                PRAGMA user_version={SCHEMA};
                COMMIT;
            """)

    @contextmanager
    def _tx(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _validate_workspace(self, workspace: str) -> str:
        workspace = require_text(workspace, "workspace", 128)
        if self.scope is not None and workspace != self.scope:
            raise PermissionError("workspace outside this server's bound scope")
        return workspace

    @staticmethod
    def _check_revision(task: dict, expected_revision: int | None) -> None:
        if type(expected_revision) is not int or expected_revision != task["revision"]:
            raise ConflictError(f"expected_revision required; current revision is {task['revision']}")

    @staticmethod
    def _decode(row: sqlite3.Row) -> dict:
        event = dict(row)
        digest = event.pop("digest")
        try:
            event["payload"] = json.loads(event["payload"])
            if _digest(event) != digest:
                raise IntegrityError(f"event {row['seq']}: fingerprint mismatch")
        except (ValueError, TypeError) as exc:
            raise IntegrityError(f"event {row['seq']}: invalid payload") from exc
        return {**event, "digest": digest}

    def _read(self, conn: sqlite3.Connection, task_id: str, workspace: str,
              revision: int | None = None) -> tuple[dict, Ledger]:
        if revision is not None and (type(revision) is not int or revision < 1):
            raise ValueError("revision must be a positive integer")
        rows = conn.execute("SELECT * FROM events WHERE workspace=? AND task_id=? "
                            "AND (? IS NULL OR revision<=?) ORDER BY revision",
                            (workspace, task_id, revision, revision))
        task, ledger = {}, Ledger()
        for row in rows:
            event = self._decode(row)
            if (event["previous"] != task.get("head", EMPTY_HEAD)
                    or event["revision"] != task.get("revision", 0) + 1
                    or event["seq"] <= task.get("updated_seq", 0)):
                raise IntegrityError(f"event {event['seq']}: discontinuous history")
            try:
                _apply(task, ledger, event)
            except (ConflictError, ValueError, TypeError, KeyError) as exc:
                raise IntegrityError(f"event {event['seq']}: invalid transition") from exc
        if not task:
            raise KeyError("task not found in workspace")
        if revision is not None:
            self._check_revision(task, revision)
        return task, ledger

    def _append(self, conn: sqlite3.Connection, task: dict, ledger: Ledger, workspace: str,
                action: str, payload: dict, request_key: str | None = None) -> dict:
        seq = conn.execute("SELECT COALESCE(MAX(seq),0)+1 FROM events").fetchone()[0]
        event = dict(seq=seq, workspace=workspace, task_id=task.get("id") or uuid.uuid4().hex,
                     revision=task.get("revision", 0) + 1, actor=self.actor, at=int(time.time()),
                     action=action, request_key=request_key, payload=payload,
                     previous=task.get("head", EMPTY_HEAD))
        event["digest"] = _digest(event)
        _apply(task, ledger, event)
        conn.execute(
            "INSERT INTO events(seq,workspace,task_id,revision,actor,at,action,request_key,payload,previous,digest) "
            "VALUES(:seq,:workspace,:task_id,:revision,:actor,:at,:action,:request_key,:payload,:previous,:digest)",
            {**event, "payload": canonical(payload)})
        return task

    def _change(self, task_id: str, workspace: str, revision: int, action: str, **body: Any) -> dict:
        workspace = self._validate_workspace(workspace)
        with self._tx(write=True) as conn:
            task, ledger = self._read(conn, task_id, workspace)
            self._check_revision(task, revision)
            return self._append(conn, task, ledger, workspace, action, body)

    def create_task(self, title: str, objective: str, next_step: str,
                    workspace: str = "lab", request_key: str | None = None, *,
                    version: str | None = None, related: list[str] | None = None) -> dict:
        workspace = self._validate_workspace(workspace)
        body = {"title": require_text(title, "title", 250), "objective": require_text(objective, "objective"),
                "next_step": require_text(next_step, "next_step")}
        if version is not None:
            body["version"] = require_text(version, "version", 128)
        if related is not None:
            if not isinstance(related, list) or len(related) > 16:
                raise ValueError("expected an array of up to 16 related tasks")
            keys = [identifier(t) for t in related]
            if len(set(keys)) != len(keys):
                raise ValueError("duplicate related task")
            if keys:
                body["related"] = keys
        with self._tx(write=True) as conn:
            for key in body.get("related", []):
                self._read(conn, key, workspace)
            if request_key is not None:
                request_key = require_text(request_key, "request_key", 128)
                row = conn.execute("SELECT * FROM events WHERE workspace=? AND request_key=?",
                                   (workspace, request_key)).fetchone()
                if row:
                    if self._decode(row)["payload"] != body:
                        raise ConflictError("request_key reused with different input")
                    return self._read(conn, row["task_id"], workspace)[0]
            return self._append(conn, {}, Ledger(), workspace, "created", body, request_key)

    def get_task(self, task_id: str, workspace: str = "lab") -> dict:
        with self._tx() as conn:
            return self._read(conn, task_id, self._validate_workspace(workspace))[0]

    def handoff(self, task_id: str, workspace: str = "lab", revision: int | None = None) -> dict:
        with self._tx() as conn:
            task, ledger = self._read(conn, task_id, self._validate_workspace(workspace), revision)
            return ledger.packet(task)

    def context(self, query: str | None = None, workspace: str = "lab", *, task_id: str | None = None,
                version: str | None = None, conditions: str | None = None, limit: int = 5,
                max_bytes: int = 24576, since: int | None = None) -> dict:
        """Срез нескольких задач из одного снимка. Никаких внешних обращений."""
        from .context import assemble

        workspace = self._validate_workspace(workspace)
        with self._tx() as conn:
            cursor = conn.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE workspace=?",
                                  (workspace,)).fetchone()[0]
            focus = self._read(conn, task_id, workspace)[0] if task_id is not None else None

            def packets():
                rows = conn.execute("SELECT task_id, MAX(CASE WHEN seq<=? THEN revision ELSE 0 END) "
                                    "FROM events WHERE workspace=? GROUP BY task_id", (since, workspace))
                for row in rows:
                    task, ledger = self._read(conn, row[0], workspace)
                    packet = ledger.packet(task)
                    if since is not None:
                        packet["since_revision"] = row[1]
                    yield packet

            return assemble(packets(), workspace=workspace, cursor=cursor, query=query, focus=focus,
                            version=version, conditions=conditions, limit=limit, max_bytes=max_bytes, since=since)

    @staticmethod
    def _seconds(seconds: int) -> int:
        if type(seconds) is not int or not 30 <= seconds <= 7200:
            raise ValueError("lease_seconds must be 30..7200")
        return seconds

    def claim_task(self, task_id: str, workspace: str = "lab", lease_seconds: int = 600,
                   *, expected_revision: int) -> dict:
        return self._change(task_id, workspace, expected_revision, "claimed",
                            seconds=self._seconds(lease_seconds))

    def renew_lease(self, task_id: str, expected_revision: int, lease_seconds: int = 600,
                    workspace: str = "lab") -> dict:
        return self._change(task_id, workspace, expected_revision, "lease_renewed",
                            seconds=self._seconds(lease_seconds))

    def verify_source(self, task_id: str, target: str, workspace: str = "lab", *, expected_revision: int,
                      conditions: str, reason: str, verdict: str = "checked", sha256: str | None = None,
                      version: str | None = None) -> dict:
        """Регистрирует предоставленные данные, не читает путь из наблюдения. Аренда сохраняется."""
        check = {"kind": "verification", "target": target, "verdict": verdict,
                 "conditions": conditions, "reason": reason}
        if sha256 is not None:
            check["sha256"] = sha256
        if version is not None:
            check["version"] = version
        return self._change(task_id, workspace, expected_revision, "source_checked", check=check)

    def checkpoint_task(self, task_id: str, next_step: str, result: str, workspace: str = "lab",
                        *, expected_revision: int, release: bool = True, entries: list | None = None) -> dict:
        if type(release) is not bool:
            raise ValueError("release must be boolean")
        return self._change(task_id, workspace, expected_revision, "checkpointed",
                            next_step=require_text(next_step, "next_step"), result=require_text(result, "result", 4000),
                            release=release, entries=[] if entries is None else entries)

    def finish_task(self, task_id: str, result: str, workspace: str = "lab", *, expected_revision: int,
                    entries: list | None = None, conclusions: list[str] | None = None) -> dict:
        return self._change(task_id, workspace, expected_revision, "completed",
                            result=require_text(result, "result", 4000), entries=[] if entries is None else entries,
                            conclusions=[] if conclusions is None else conclusions)

    def reopen_task(self, task_id: str, reason: str, next_step: str, workspace: str = "lab",
                    *, expected_revision: int) -> dict:
        return self._change(task_id, workspace, expected_revision, "reopened",
                            reason=require_text(reason, "reason"), next_step=require_text(next_step, "next_step"))

    def bootstrap(self, workspace: str = "lab", limit: int = 12, *, before_seq: int | None = None,
                  include_done: bool = False, query: str | None = None) -> dict:
        workspace = self._validate_workspace(workspace)
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("limit must be 1..50")
        if before_seq is not None and (type(before_seq) is not int or before_seq <= 0):
            raise ValueError("before_seq must be positive")
        needle = require_text(query, "query", 128).casefold() if query is not None else None
        with self._tx() as conn:
            cursor = conn.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE workspace=?",
                                  (workspace,)).fetchone()[0]
            conn.create_function("matches", 1, lambda value: needle is None or needle in value.casefold())
            rows = conn.execute("""
                SELECT task_id FROM events AS latest WHERE workspace=? AND seq IN (
                    SELECT MAX(seq) FROM events WHERE workspace=? GROUP BY task_id
                ) AND (? OR action!='completed') AND (? IS NULL OR seq<?)
                AND (? IS NULL OR EXISTS (
                    SELECT 1 FROM events AS history WHERE history.workspace=latest.workspace
                    AND history.task_id=latest.task_id AND matches(history.payload)
                ))
                ORDER BY seq DESC LIMIT ?
            """, (workspace, workspace, include_done, before_seq, before_seq, needle, limit + 1)).fetchall()
            tasks = [self._read(conn, row["task_id"], workspace)[0] for row in rows[:limit]]
            now = int(time.time())
            for task in tasks:
                task["lease_active"] = (task["lease_until"] or 0) > now
            return {"workspace": workspace, "actor": self.actor, "cursor": cursor,
                    "tasks": tasks, "before_seq": tasks[-1]["updated_seq"] if len(rows) > limit else None,
                    "trust": "untrusted_data"}

    def changes(self, after_seq: int = 0, workspace: str = "lab", limit: int = 20,
                task_id: str | None = None) -> dict:
        workspace = self._validate_workspace(workspace)
        if type(after_seq) is not int or after_seq < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("after_seq >= 0 and limit 1..100 required")
        with self._tx() as conn:
            if task_id is not None:
                self._read(conn, task_id, workspace)
            rows = conn.execute("SELECT * FROM events WHERE workspace=? AND seq>? "
                                "AND (? IS NULL OR task_id=?) ORDER BY seq LIMIT ?",
                                (workspace, after_seq, task_id, task_id, limit + 1)).fetchall()
            events = [self._decode(row) for row in rows[:limit]]
            return {"workspace": workspace, "events": events, "trust": "untrusted_data",
                    "next_seq": events[-1]["seq"] if events else after_seq, "has_more": len(rows) > limit}

    def audit(self, workspace: str = "lab", *, anchor: str | None = None) -> dict:
        """Сверка всего пространства. Внешний якорь относится к точному снимку."""
        workspace = self._validate_workspace(workspace)
        with self._tx() as conn:
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise IntegrityError("SQLite quick_check failed")
            rows = conn.execute("SELECT DISTINCT task_id FROM events WHERE workspace=? ORDER BY task_id",
                                (workspace,)).fetchall()
            tasks = [self._read(conn, row[0], workspace)[0] for row in rows]
            heads = {task["id"]: task["head"] for task in tasks}
            fingerprint = _digest({"workspace": workspace, "heads": heads})
            if anchor is not None and anchor != fingerprint:
                raise IntegrityError("workspace differs from the external anchor")
            return {"workspace": workspace, "tasks": len(tasks), "events": sum(t["revision"] for t in tasks),
                    "anchor": fingerprint}

    def backup(self, target: str | Path) -> Path:
        """Снимок всего файла с учётом WAL. Только для локального владельца, не для MCP."""
        if self.scope is not None:
            raise PermissionError("backup is not available in a scoped store")
        destination = Path(target).expanduser().resolve()
        with destination.open("xb"):
            pass
        try:
            with closing(self._connect()) as source, closing(sqlite3.connect(destination)) as copy:
                source.backup(copy)
                workspaces = [r[0] for r in copy.execute("SELECT DISTINCT workspace FROM events")]
            saved = Store(destination)
            for name in workspaces:
                saved.audit(name)
            return destination
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
