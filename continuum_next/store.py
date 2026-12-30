"""Локальная координация Continuum. Единственное состояние — журнал публичных событий."""
from __future__ import annotations

from contextlib import closing, contextmanager
from hashlib import sha256, sha512
from pathlib import Path
from typing import Any, Callable, Iterator
import json
import os
import re
import sqlite3
import tempfile
import time
import uuid

from . import applicability, impact, review_scope, rules, search_index
from .embeddings import EncoderError
from .watch import restrict
from .ledger import Ledger, canonical, identifier, references, require_text


DEFAULT_DB = Path(".continuum-next") / "state.sqlite3"
APPLICATION = 0x434E5854  # CNXT
SCHEMA = 3
EMPTY_HEAD = "0" * 64


class ConflictError(RuntimeError):
    """A revision or lease conflict. Caller must re-read before retrying."""


class AmbiguousTarget(ValueError):
    """В вопросе упомянут другой объект из того же снимка."""


class IntegrityError(RuntimeError):
    """Запись/снимок не прошли проверку. Публикация запрещена."""


def _publish_backup(staged: Path, destination: Path) -> None:
    # В Windows rename не заменяет существующий файл. POSIX rename заменяет.
    if os.name == "nt":
        os.rename(staged, destination)
    else:
        os.link(staged, destination)


def storage_busy(error: sqlite3.Error) -> bool:
    """Расширенные коды SQLite сохраняют основной код в младшем байте."""
    return getattr(error, "sqlite_errorcode", 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def _workspace_heads(conn: sqlite3.Connection, workspace: str) -> list:
    """Отпечатки последних событий, а не только общий номер хвоста."""
    # seq — первичный ключ всей таблицы. После отбора в workspace читаем
    # нужные события по этому ключу без второго обхода индекса пространства.
    return [tuple(row) for row in conn.execute("""
        SELECT task_id, digest FROM events WHERE seq IN (
            SELECT MAX(seq) FROM events WHERE workspace=? GROUP BY task_id
        ) ORDER BY task_id""", (workspace,))]


def _digest(event: dict) -> str:
    return sha256(canonical(event).encode()).hexdigest()


def _compare_checkpoint(task: dict, conn: review_scope.Connection) -> None:
    """Сравнение относится к читателю. В журнал и поисковый индекс попадает только место записи."""
    saved = task.get("checkpoint_origin")
    current = conn.binding["origin"] if conn.binding else {}
    if not saved or "head" not in current:
        return
    head_changed = None
    if saved["git_head"] is not None and current["head"] is not None:
        head_changed = saved["git_head"] != current["head"]
    task["checkpoint_origin"] = {**saved, "checkout_changed": saved["checkout_id"] != current["checkout_id"],
                                 "head_changed": head_changed}


def _apply(task: dict, ledger: Ledger, event: dict, conn: review_scope.Connection, *, replay_store=None) -> None:
    """Один интерпретатор для записи и восстановления, без зависимости от текущего времени."""
    action, body = event["action"], event["payload"]
    actor, now, revision = event["actor"], event["at"], event["revision"]
    prior = {}
    for group in body.get("scoped_prior", ()):
        if review_scope.applies(conn, group["scope"]):
            prior.update(group["prior"])
    prior.update(body.get("prior", {}))
    if action in ("rule_published", "rule_retired"):
        rules.apply(task, ledger, event)
        if prior:
            impact.mark_inherited(ledger, prior, actor, revision)
    elif not task:
        if action != "created":
            raise ValueError("missing creation event")
        task.update(id=event["task_id"], workspace=event["workspace"], created_at=now,
                    status="open", lease_owner=None, lease_until=None, result="", conclusions=[], **body)
    elif action == "source_reviewed":
        # Это событие применимости, не перехват аренды и не пересмотр исторического решения.
        changes = body["changes"]
        if any(type(n) is not int or not 0 <= n < len(changes) for n in body["checks"].values()):
            raise ValueError("invalid source review reference")
        checks = {k: {**changes[n], "review_id": body["review_id"]} for k, n in body["checks"].items()}
        impact.mark(ledger, checks, actor, revision)
        for item in body.get("returns", []):
            ledger.checks.note_identity(item)
    elif "rule" in task:
        raise ConflictError("use the project rule API to revise a rule")
    elif action == "reopened":
        if task["status"] != "done":
            raise ConflictError("only a finished task may be reopened")
        task.update(status="open", result="", conclusions=[], next_step=body["next_step"])
        task.pop("completion", None)
    elif task["status"] == "done":
        raise ConflictError("completed task; reopen explicitly with a reason")
    elif action == "claimed":
        if task["lease_owner"] and task["lease_owner"] != actor and task["lease_until"] > now:
            raise ConflictError(f"task leased until epoch {task['lease_until']}")
        # Ранее журнал разрешал сокращение через claim. При replay сохраняем старый срок.
        if replay_store is None and task["lease_owner"] == actor and task["lease_until"] > now + body["seconds"]:
            raise ConflictError("claim would shorten the current lease; use renew")
        task.update(status="active", lease_owner=actor, lease_until=now + body["seconds"])
    else:
        if task["lease_owner"] != actor or (task["lease_until"] or 0) <= now:
            raise ConflictError("task must have a live lease owned by this actor")
        if action == "lease_renewed":
            task["lease_until"] = max(task["lease_until"], now + body["seconds"])
        elif action in ("source_checked", "checkpointed", "completed"):
            entries = [body["check"]] if action == "source_checked" else body["entries"]
            if not review_scope.applies(conn, body.get("review_scope")):
                entries = [row for row in entries if row.get("kind") != "verification"
                           or row.get("verdict") == "invalidated"]
            elif replay_store is not None:
                entries = impact.projected_checks(replay_store, conn, ledger, event, entries)
            ledger.publish(entries, actor, revision)
            if prior:
                impact.mark_inherited(ledger, prior, actor, revision)
        else:
            raise ValueError("unknown event action")
        if action in ("checkpointed", "completed"):
            # Новый шаг от старого клиента тоже заменяет прежнюю привязку.
            task.pop("checkpoint_origin", None)
            done = action == "completed"
            if done:
                claims = ledger.assess()
                conclusions = references(body["conclusions"], claims)
                blocked = [key for key in conclusions if claims[key]["state"] != "supported"]
                # Завершение в другой проекции остаётся историческим фактом,
                # даже если здесь основания неприменимы. Новую запись проверяем всегда.
                if blocked and not (replay_store is not None and body.get("review_view")):
                    raise ConflictError("unresolved conclusions: " + ", ".join(blocked))
                task.update(status="done", next_step="", conclusions=conclusions)
                if correction := body.get("correction"):
                    task["superseded_by"] = identifier(correction["task_id"])
                    task["related"] = [task["superseded_by"]]
                if "delivery" in task:
                    # Старый писатель мог не знать политику. Не повышаем такую сдачу до проверенной.
                    task["completion"] = body.get("completion", "unverified")
            else:
                task.update(status="open" if body["release"] else "active", next_step=body["next_step"])
                if origin := body.get("checkpoint_origin"):
                    task["checkpoint_origin"] = {**origin, "revision": revision}
            task["result"] = body["result"]
            if done or body["release"]:
                task.update(lease_owner=None, lease_until=None)
    task.update(revision=revision, updated_seq=event["seq"], head=event["digest"])


class Store:
    def __init__(self, db_path: str | Path = DEFAULT_DB, *, actor: str | None = None,
                 scope: str | None = None, watch: str | Path | None = None,
                 encoder_dir: str | Path | None = None, create: bool = True, lazy: bool = False,
                 review_scope: str | None = None, strict: bool = False):
        self.strict = applicability.flag(strict)
        self.review_scope = review_scope
        self.path = Path(db_path).expanduser().resolve()
        self.actor = require_text(actor if actor is not None else f"instance:{uuid.uuid4().hex[:12]}",
                                  "actor", 128)
        self.scope = require_text(scope, "scope", 128) if scope is not None else None
        self.encoder_dir = Path(encoder_dir).expanduser().resolve() if encoder_dir is not None else None
        self.watch = None
        if watch is not None:
            from .watch import Watch
            self.watch = Watch(Path(watch))
        self._create = create
        self._deferred = lazy and create and not self.path.exists()
        if self._deferred:
            return
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self, *, create: bool = False) -> sqlite3.Connection:
        # После первичной инициализации пропавший журнал не заменяем пустым файлом.
        location = self.path if create else self.path.as_uri() + "?mode=rw"
        conn = sqlite3.connect(location, uri=not create, timeout=12.0, isolation_level=None,
                               factory=review_scope.Connection)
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
        with closing(self._connect(create=self._create)) as conn:
            # Маркер приложения, версия и наличие таблиц должны принадлежать
            # одному снимку, даже если соседний процесс только создаёт файл.
            conn.execute("BEGIN")
            app = conn.execute("PRAGMA application_id").fetchone()[0]
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if (app == APPLICATION and version in (1, 2, SCHEMA)
                    and conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='events'").fetchone()):
                return
            if not self._create or app or version or conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                raise IntegrityError("not a Continuum Next database or unsupported version")
            conn.commit()
            if conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise IntegrityError("could not enable SQLite WAL")
            self._create_tables(conn)

    @staticmethod
    def _create_tables(conn: sqlite3.Connection) -> None:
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
                CREATE INDEX IF NOT EXISTS reviews_by_workspace ON events(workspace, seq)
                    WHERE action='source_reviewed' AND request_key IS NOT NULL;
                CREATE INDEX IF NOT EXISTS scoped_by_task ON events(workspace, task_id) WHERE {impact.SCOPED};
                CREATE TRIGGER IF NOT EXISTS events_no_update
                    BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT, 'immutable event'); END;
                CREATE TRIGGER IF NOT EXISTS events_no_delete
                    BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT, 'immutable event'); END;
                PRAGMA application_id={APPLICATION};
                PRAGMA user_version={SCHEMA};
                COMMIT;
            """)

    @contextmanager
    def _tx(self, *, write: bool = False, defer_lock: bool = False) -> Iterator[sqlite3.Connection]:
        # Запуск MCP и поиск в пустой папке не оставляют ни файла, ни каталога.
        # Перечитываем наличие файла: другая сессия могла уже сохранить первую запись.
        if self._deferred and (write or self.path.exists()):
            if write:
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._initialize()
            self._deferred = False
        if self._deferred:
            conn = sqlite3.connect(":memory:", isolation_level=None, factory=review_scope.Connection)
            conn.row_factory = sqlite3.Row
            self._create_tables(conn)
        else:
            conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE" if write and not defer_lock else "BEGIN")
            project = getattr(self, "project", None)
            conn.binding = review_scope.resolve(project, self.review_scope)
            yield conn
            if conn.binding and review_scope.resolve(project, self.review_scope) != conn.binding:
                raise ConflictError("Git HEAD or branch changed during transaction; retry")
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _prepare_write(conn: sqlite3.Connection) -> None:
        # Повтор идемпотентной команды может взять блокировку, но ничего не записать.
        # Мигрируем только вместе с первым новым событием или явной перестройкой.
        if conn.execute("PRAGMA user_version").fetchone()[0] == 1:
            conn.execute("CREATE INDEX IF NOT EXISTS reviews_by_workspace ON events(workspace, seq) "
                         "WHERE action='source_reviewed' AND request_key IS NOT NULL")
            conn.execute("PRAGMA user_version=2")

    def _validate_workspace(self, workspace: str) -> str:
        workspace = require_text(workspace, "workspace", 128)
        if self.scope is not None and workspace != self.scope:
            raise PermissionError("workspace outside this server's bound scope")
        if self.watch and workspace != self.watch.workspace:
            raise PermissionError("workspace does not match the watch manifest")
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
              revision: int | None = None, *, emit: Callable[[dict], None] | None = None) -> tuple[dict, Ledger]:
        task, ledger = self._replay(conn, task_id, workspace, revision, emit=emit)
        pending = []
        # У 2.3.0 возможны цепочки «правило из правила». Идём только к более
        # ранним событиям и восстанавливаем снизу вверх, без рекурсии.
        while ref := rules.legacy_origin(task, ledger.claims.values()):
            key, rev = ref.get("task_id"), ref.get("revision")
            pinned = conn.execute("SELECT 1 FROM events WHERE workspace=? AND task_id=? "
                                  "AND revision=? AND digest=? AND seq<?",
                                  (workspace, key, rev, ref.get("head"), task["updated_seq"])).fetchone()
            if not pinned:
                rules.restore_basis(task, ledger, None)
                break
            pending.append((task, ledger))
            task, ledger = self._replay(conn, key, workspace, rev)
        while pending:
            source = task, ledger
            task, ledger = pending.pop()
            rules.restore_basis(task, ledger, source)
        return task, ledger

    def _replay(self, conn: sqlite3.Connection, task_id: str, workspace: str,
                revision: int | None, *, emit: Callable[[dict], None] | None = None,
                resume: tuple[dict, Ledger] | None = None) -> tuple[dict, Ledger]:
        if revision is not None and (type(revision) is not int or revision < 1):
            raise ValueError("revision must be a positive integer")
        if resume is None:
            task, ledger = {}, Ledger()
            rows = conn.execute("SELECT * FROM events WHERE workspace=? AND task_id=? "
                                "AND (? IS NULL OR revision<=?) ORDER BY revision",
                                (workspace, task_id, revision, revision))
        else:
            # Только продолжение проверенного префикса той же транзакции.
            task, ledger = resume
            rows = conn.execute("SELECT * FROM events WHERE workspace=? AND task_id=? "
                                "AND revision>? AND revision<=? ORDER BY revision",
                                (workspace, task_id, task["revision"], revision))
        for row in rows:
            event = self._decode(row)
            if (event["previous"] != task.get("head", EMPTY_HEAD)
                    or event["revision"] != task.get("revision", 0) + 1
                    or event["seq"] <= task.get("updated_seq", 0)):
                raise IntegrityError(f"event {event['seq']}: discontinuous history")
            if emit is not None:
                emit(event)
            try:
                body = event["payload"]
                if event["action"] == "source_reviewed" and not review_scope.applies(conn, body.get("review_scope")):
                    task.update(revision=event["revision"], updated_seq=event["seq"], head=event["digest"])
                    continue
                _apply(task, ledger, event, conn, replay_store=self)
            except (ConflictError, ValueError, TypeError, KeyError) as exc:
                raise IntegrityError(f"event {event['seq']}: invalid transition") from exc
        if not task:
            raise KeyError("task not found in workspace")
        if revision is not None:
            self._check_revision(task, revision)
        return task, ledger

    def _append(self, conn: sqlite3.Connection, task: dict, ledger: Ledger, workspace: str,
                action: str, payload: dict, request_key: str | None = None) -> dict:
        if conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA:
            records = payload.get("entries")
            rows = [payload, payload.get("rule", {}), *payload.get("basis", [])]
            if isinstance(records, list):
                rows.extend(records)
            if conn.binding or self.strict or any(isinstance(row, dict) and
                    ("complete_basis" in row or "project_version" in row or "delivery" in row) for row in rows):
                raise ConflictError("2.3 policies require upgrade on a copy")
        seq = conn.execute("SELECT COALESCE(MAX(seq),0)+1 FROM events").fetchone()[0]
        key = task.get("id") or (rules.task_id(workspace, payload["rule"]["key"])
                                 if action == "rule_published" else uuid.uuid4().hex)
        if conn.binding:
            origin = conn.binding["origin"]
            if action == "checkpointed" and "head" in origin:
                payload = {**payload, "checkpoint_origin": {"checkout_id": origin["checkout_id"],
                                                           "git_head": origin["head"]}}
            entries = payload.get("entries")
            if action == "source_checked" or (isinstance(entries, list) and any(
                    isinstance(row, dict) and row.get("kind") == "verification" for row in entries)):
                payload = {**payload, "review_scope": conn.binding["target"]}
        if action == "source_checked":
            impact.publication_checks(self, conn, workspace, ledger, [payload["check"]])
        elif action in ("checkpointed", "completed", "rule_published"):
            entries = ([*payload.get("basis", []), rules.evidence(payload["rule"])]
                       if action == "rule_published" else payload["entries"])
            if isinstance(entries, list):
                payload = {**payload, **impact.publication_history(self, conn, workspace, ledger, entries)}
                if action == "completed" and (conn.binding or payload.get("scoped_prior")
                                               or key in impact.scoped_tasks(conn, workspace)):
                    payload["review_view"] = conn.binding or {"target": {"kind": "project"}}
        event = dict(seq=seq, workspace=workspace, task_id=key,
                     revision=task.get("revision", 0) + 1, actor=self.actor, at=int(time.time()),
                     action=action, request_key=request_key, payload=payload,
                     previous=task.get("head", EMPTY_HEAD))
        event["digest"] = _digest(event)
        _apply(task, ledger, event, conn)
        self._prepare_write(conn)
        search_index.ensure_schema(conn)
        conn.execute(
            "INSERT INTO events(seq,workspace,task_id,revision,actor,at,action,request_key,payload,previous,digest) "
            "VALUES(:seq,:workspace,:task_id,:revision,:actor,:at,:action,:request_key,:payload,:previous,:digest)",
            {**event, "payload": canonical(payload)})
        search_index.update(conn, ledger.packet(task))
        return task

    def _change(self, task_id: str, workspace: str, revision: int, action: str, *,
                strict: bool = False, conditions: str | None = None, version: str | None = None,
                selected: list[str] | None = None, unverified: bool = False, **body: Any) -> dict:
        workspace = self._validate_workspace(workspace)
        strict = applicability.flag(strict) or self.strict
        with self._tx(write=True) as conn:
            task, ledger = self._read(conn, task_id, workspace)
            self._check_revision(task, revision)
            policy = task.get("delivery")
            if policy:
                strict = True
            accepted = body.get("conclusions") or (selected if strict else None)
            if unverified and (not policy or not policy["allow_unverified"] or body["conclusions"]):
                raise ConflictError("unverified completion requires explicit permission and no conclusions")
            if policy and action == "completed":
                if not unverified:
                    if not isinstance(accepted, list) or not set(policy["required"]) <= {identifier(k) for k in accepted}:
                        raise ConflictError("missing required conclusions: " + ", ".join(policy["required"]))
                    require_text(conditions, "conditions", 500)
                    if not self._target_version(task, version):
                        raise ConflictError("verified completion requires a project version")
                body["completion"] = "unverified" if unverified else "verified"
            entries = [body["check"]] if action == "source_checked" else body.get("entries")
            checks = [c for c in entries if isinstance(c, dict) and c.get("kind") == "verification"
                      and c.get("verdict") == "checked"] if policy and isinstance(entries, list) else []
            guarded = bool(policy and (accepted or checks))
            if guarded:
                self._check_delivery_profile(policy)
                target = self._target_version(task, version)
                before = self._observe()
            saved = self._append(conn, task, ledger, workspace, action, body)
            if checks:
                # После подтверждённой смены основания даже новые совпадающие
                # байты не аттестуют старое наблюдение: нужен новый evidence ID.
                changed = {row["target"] for row in ledger.checks.history if row["verdict"] == "changed"}
                measured = applicability.measured_sources(before)
                for check in checks:
                    if check["target"] in changed:
                        raise ConflictError("reviewed source requires a new observation, not a check of the old one")
                    if policy.get("watch"):
                        source = ledger.evidence[check["target"]]["source"]
                        identity = {k: check[k] for k in ("version", "sha256") if k in check}
                        if measured.get((source, check["conditions"])) != identity:
                            raise ConflictError("verification does not match the live watch measurement")
            if accepted:
                if selected and any(key not in ledger.claims for key in selected):
                    raise ValueError("unknown selected claim")
                self._guard_conclusions(saved, ledger, before if guarded else self._observe(),
                                        strict=strict, conditions=conditions,
                                        version=target if guarded else version, accepted=accepted)
            if guarded:
                self._check_delivery_profile(policy)
                if target != self._target_version(saved, version):
                    raise ConflictError("project version changed during publication; inspect the new snapshot")
                if before != self._observe():
                    raise ConflictError("watch changed during publication; inspect the new snapshot")
            return saved

    def _check_delivery_profile(self, policy: dict) -> None:
        if policy.get("watch"):
            if not self.watch or self.watch.profile_digest != policy["watch"]:
                raise ConflictError("required watch profile missing or changed")
            self.watch.check_profile()

    def create_task(self, title: str, objective: str, next_step: str,
                    workspace: str = "lab", request_key: str | None = None, *,
                    version: str | None = None, related: list[str] | None = None,
                    complete_basis: bool = False, required_conclusions: list[str] | None = None,
                    allow_unverified: bool = False) -> dict:
        workspace = self._validate_workspace(workspace)
        body = {"title": require_text(title, "title", 250), "objective": require_text(objective, "objective"),
                "next_step": require_text(next_step, "next_step")}
        if version is not None:
            body["version"] = require_text(version, "version", 128)
        if applicability.flag(complete_basis, "complete_basis"):
            body["complete_basis"] = True
        if applicability.flag(allow_unverified, "allow_unverified") and required_conclusions is None:
            raise ValueError("allow_unverified requires a delivery policy")
        if required_conclusions is not None:
            body["delivery"] = self._delivery_policy(required_conclusions, allow_unverified)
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
                    if self._decode(row)["payload"] != body or row["action"] != "created":
                        raise ConflictError("request_key reused with different input")
                    return self._read(conn, row["task_id"], workspace)[0]
                if request_key.startswith("impact:"):
                    raise ValueError("reserved request_key prefix: impact:")
            return self._append(conn, {}, Ledger(), workspace, "created", body, request_key)

    def _delivery_policy(self, required: list[str], allow_unverified: bool = False) -> dict:
        if not isinstance(required, list) or not 1 <= len(required) <= 16:
            raise ValueError("expected 1..16 required conclusions")
        if len({identifier(key) for key in required}) != len(required):
            raise ValueError("duplicate required conclusion")
        policy = dict(required=required, allow_unverified=allow_unverified)
        if self.watch:
            self.watch.check_profile()
            policy["watch"] = self.watch.profile_digest
        return policy

    def get_task(self, task_id: str, workspace: str = "lab") -> dict:
        with self._tx() as conn:
            return self._read(conn, task_id, self._validate_workspace(workspace))[0]

    def pinned_handoff(self, task_id: str, workspace: str = "lab", revision: int | None = None,
                       watch_digest: str | None = None) -> dict:
        if watch_digest is None and revision is not None:
            return self.handoff(task_id, workspace, revision)
        if watch_digest is not None and (type(revision) is not int or revision < 1):
            raise ValueError("pin the task revision with watch_digest")
        packet = self.handoff(task_id, workspace)
        task = packet["task"]
        if watch_digest is not None and (task["revision"] != revision
                                         or packet.get("watch", {}).get("digest") != watch_digest):
            raise ConflictError("watch preview changed; start with page one")
        task["lease_active"] = (task["lease_until"] or 0) > int(time.time())
        return packet

    def task_diff(self, task_id: str, workspace: str = "lab", *, from_revision: int, to_revision: int,
                  compare_applicability: bool = False, version: str | None = None,
                  conditions: str | None = None, strict: bool = False) -> dict:
        """Две явные ревизии в одной проекции журнала. Не проверяет текущие источники."""
        from .task_diff import compare, snapshot

        workspace = self._validate_workspace(workspace)
        if (type(from_revision) is not int or type(to_revision) is not int
                or not 1 <= from_revision <= to_revision < 2**63):
            raise ValueError("expected 1 <= from_revision <= to_revision within SQLite integer range")
        strict = applicability.flag(strict) or self.strict
        target = None
        if applicability.flag(compare_applicability, "compare_applicability"):
            target = dict(version=require_text(version, "version", 128),
                          conditions=require_text(conditions, "conditions", 500), strict=strict)
        elif version is not None or conditions is not None:
            raise ValueError("version and conditions require compare_applicability")
        actions: dict[str, int] = {}

        def count(event: dict) -> None:
            if event["revision"] > from_revision:
                action = event["action"]
                actions[action] = actions.get(action, 0) + 1

        with self._tx() as conn:
            prefix = self._read(conn, task_id, workspace, from_revision)
            left = snapshot(*prefix, target=target)
            if from_revision == to_revision:
                right = left
            elif "rule" in prefix[0]:
                # Для прежних правил _read восстанавливает основания отдельно для каждой редакции.
                right = snapshot(*self._read(conn, task_id, workspace, to_revision, emit=count), target=target)
            else:
                end = self._replay(conn, task_id, workspace, to_revision, emit=count, resume=prefix)
                right = snapshot(*end, target=target)
            return compare(left, right, review_scope.fingerprint(conn.binding), actions)

    def select(self, task_id: str, ids: list[str], workspace: str = "lab", *, revision: int | None = None,
               watch_digest: str | None = None, version: str | None = None,
               conditions: str | None = None, strict: bool = False, require_origin: bool = False,
               joint: bool = False, evidence_mode: str = "full", page: str | None = None,
               max_bytes: int = 24576) -> dict:
        from . import selection_pages
        from .context import check_evidence_mode

        if page is None and max_bytes != 24576:
            raise ValueError("use page=first to set max_bytes for select")
        if evidence_mode == "refs" and not joint and page is None:
            raise ValueError("evidence_mode=refs requires joint=true (--joint) or page=first")
        check_evidence_mode(evidence_mode, for_use=joint or page is not None)
        live = revision is None or watch_digest is not None
        result, snapshot = self._selection(
            task_id, ids, workspace, revision=revision, watch_digest=watch_digest,
            version=version, conditions=conditions, strict=strict, require_origin=require_origin,
            joint=joint, live=live, bind=page is not None)
        if evidence_mode == "refs":
            selection_pages.omit_quotes(result)
        if page is None:
            return result
        return selection_pages.pack_selection(result, snapshot=snapshot, live=live, page=page, max_bytes=max_bytes,
                                              revision=revision, watch_digest=watch_digest)

    def _selection(self, task_id, ids, workspace, *, revision, watch_digest, version, conditions, strict,
                   require_origin, joint, live, bind, other_names=()):
        from . import selection_pages
        from .lineage import origin_guard
        from .selection import select_claims

        joint = applicability.flag(joint, "joint")
        strict = applicability.flag(strict) or self.strict
        options = dict(ids=ids, version=version, conditions=conditions, strict=strict,
                       require_origin=require_origin, joint=joint)
        require_origin = applicability.flag(require_origin, "require_origin") or joint
        strict = strict or joint
        if not live:
            if joint:
                raise ValueError("joint needs a live selection, not a historical revision")
            if require_origin:
                raise ValueError("require_origin needs a live selection, not a historical revision")
        if watch_digest is not None and (type(revision) is not int or revision < 1):
            raise ValueError("pin the task revision with watch_digest")
        workspace = self._validate_workspace(workspace)
        target = self._target_version({}, version) if live else version
        signals = self._observe() if live else []
        snapshot = None
        with self._tx() as conn:
            packet, pending = self._handoff(conn, task_id, workspace, None if live else revision, signals)
            if other_names and any(claim["id"] in other_names for claim in packet["claims"]):
                raise AmbiguousTarget("query mentions another claim")
            task = packet["task"]
            if live and revision is not None:
                if packet.get("watch", {}).get("digest") != watch_digest:
                    raise ConflictError("watch preview changed; start with page one")
                self._check_revision(task, revision)
            origins = []
            guard = None
            if live and (require_origin or task.get("rule", {}).get("require_origin")):
                check = origin_guard(self, conn, version=target, conditions=conditions, strict=strict,
                                     signals=signals, pending=pending, registered_only=not require_origin)

                def guard(record, decisions):
                    origins.extend(check(record, decisions))

            result = select_claims(packet, ids, version=target, conditions=conditions, strict=strict,
                                   origin_guard=guard, for_use=live and bool(bind or guard or task.get("delivery")),
                                   joint=joint)
            if bind:
                options.update(target=target, watch=result.get("watch"))
                snapshot = selection_pages.snapshot(self, conn, task, signals, live=live, origins=origins,
                                                    selection=options)
            if live and (joint or bind) and self.watch:
                self.watch.check_profile()
                if signals != self._observe():
                    raise ConflictError("watch changed during selection; retry")
        if live and version is None and target != self._target_version({}, None):
            raise ConflictError("Git HEAD changed while selecting claims; retry")
        return result, snapshot

    def handoff(self, task_id: str, workspace: str = "lab", revision: int | None = None, *,
                evidence_ids: list[str] | None = None, live: bool | None = None, head: str | None = None,
                claim_ids: list[str] | None = None, watch_digest: str | None = None, snapshot: str | None = None,
                version: str | None = None, conditions: str | None = None, strict: bool = False,
                require_origin: bool = False, joint: bool = False, page: str | None = None,
                max_bytes: int = 24576) -> dict:
        from . import selection_pages

        workspace = self._validate_workspace(workspace)
        selection = (claim_ids, watch_digest, snapshot, version, conditions)
        if evidence_ids is None:
            if (any(value is not None for value in (*selection, head, live, page))
                    or strict or require_origin or joint or max_bytes != 24576):
                raise ValueError("addressed handoff requires evidence_ids")
            signals = self._observe() if revision is None else []
            with self._tx() as conn:
                packet, _ = self._handoff(conn, task_id, workspace, revision, signals)
                if revision is None:
                    _compare_checkpoint(packet["task"], conn)
                return packet

        if type(revision) is not int or not 1 <= revision < 2**63:
            raise ValueError("pin the task revision to read evidence_ids")
        if applicability.flag(live, "live"):
            if not claim_ids:
                raise ValueError("live evidence requires claim_ids and the original selection options")
            records, pin = self._selection(
                task_id, claim_ids, workspace, revision=revision, watch_digest=watch_digest, version=version,
                conditions=conditions, strict=strict, require_origin=require_origin, joint=joint, live=True, bind=True)
            if snapshot is not None and snapshot != pin:
                raise ConflictError("selection snapshot changed; restart with the first page")
        else:
            if any(value is not None for value in selection) or strict or require_origin or joint:
                raise ValueError("historical quotes cannot use live selection options")
            with self._tx() as conn:
                records, _ = self._handoff(conn, task_id, workspace, revision, [])
                pin = selection_pages.snapshot(self, conn, records["task"], [], live=False)
        result = selection_pages.quotes(records, evidence_ids, live=live)
        if head is not None and result["head"] != head:
            raise ConflictError("task head changed; restart with the first page")
        request = dict(evidence_ids=evidence_ids, head=head, snapshot=snapshot)
        return selection_pages.pack(result, snapshot=pin, live=live, page="first" if page is None else page,
                                    max_bytes=max_bytes, request=request)

    def _handoff(self, conn, task_id, workspace, revision, signals, *, projection=None):
        task, ledger = self._read(conn, task_id, workspace, revision)
        pending, notices = self._pending(conn, workspace, signals) if projection is None else projection
        if task_id in pending:
            impact.mark(ledger, pending[task_id], "watch", task["revision"], pending=True)
        packet = ledger.packet(task)
        if self.strict or "delivery" in task:
            packet["strict"] = True
        if revision is None:
            self._restrict_context(conn, packet, signals)
            if notices:
                packet["watch"] = notices
                if task.get("delivery") or task.get("complete_basis") or any(
                        c.get("complete_basis") for c in packet["claims"]):
                    monitored = applicability.measured_sources(signals)
                    for obs in packet["evidence"]:
                        env = obs.get("conditions") or obs.get("verification", {}).get("conditions")
                        if measured := monitored.get((obs["source"], env)):
                            obs["measured"] = measured
        return packet, pending

    def recommend(self, task_id: str, workspace: str = "lab", *, version: str, conditions: str,
                  max_seconds: int | None = None, max_cost: int | None = None, max_risk: int | None = None,
                  retry_failed: list[str] | None = None, strict: bool = False,
                  objective: str = "score", compare_history: bool = False,
                  direct_confirmation: bool = False, policy: dict | None = None,
                  revision: int | None = None, watch_digest: str | None = None,
                  snapshot: str | None = None, offset: int = 0) -> dict:
        """Прочитать только явно связанные задачи. Не запускать опыт и не менять журнал."""
        from . import planning
        from .lineage import origin_guard

        workspace = self._validate_workspace(workspace)
        options = dict(version=version, conditions=conditions, max_seconds=max_seconds, max_cost=max_cost,
                       max_risk=max_risk, retry_failed=retry_failed, objective=objective,
                       compare_history=compare_history, strict=applicability.flag(strict) or self.strict)
        direct = applicability.flag(direct_confirmation, "direct_confirmation")
        if objective != "note_rank" and not direct and policy is None:
            if snapshot is not None or type(offset) is not int or offset:
                raise ValueError("snapshot and offset require an extended recommendation")
            return planning.recommend(self.pinned_handoff(task_id, workspace, revision, watch_digest), **options)

        version = options["version"] = require_text(version, "version", 128)
        conditions = options["conditions"] = require_text(conditions, "conditions", 500)
        ids = planning.policy_task_ids(policy, workspace=workspace, task_id=task_id, version=version,
                                       conditions=conditions) if policy is not None else []
        if watch_digest is not None and revision is None:
            raise ValueError("pin the task revision with watch_digest")
        if self.watch:
            self.watch.check_profile()
            if revision is not None and watch_digest is None:
                raise ValueError("extended recommendations require a live revision and watch_digest")
        signals = self._observe()
        with self._tx() as conn:
            # Одна транзакция, один план пересмотра и один набор сигналов для всех методов.
            projection = self._pending(conn, workspace, signals)
            pending, notices = projection
            packet, _ = self._handoff(conn, task_id, workspace, None, signals, projection=projection)
            if revision is not None:
                self._check_revision(packet["task"], revision)
            if watch_digest is not None and (not notices or notices["digest"] != watch_digest):
                raise ConflictError("watch preview changed; start with page one")
            history = [self._handoff(conn, key, workspace, None, signals, projection=projection)[0]
                       for key in ids]
            guard = origin_guard(self, conn, version=version, conditions=conditions, strict=True,
                                 signals=signals, pending=pending)
            origins = []
            for record in [packet, *history]:
                if record["task"].get("rule", {}).get("origin"):
                    rows = applicability.evaluate(record, version=version, conditions=conditions,
                                                  strict=True, signals=signals)
                    origins.extend(guard(record, rows))
                    if any("origin_issue" in row for row in rows.values()):
                        record["profile_issue"] = "origin_unavailable"
            packet["planning_basis"] = _digest([workspace, conn.binding, origins, signals,
                                                self.watch.profile_digest if self.watch else None])
        result = planning.recommend(packet, **options, direct_confirmation=direct, policy=policy,
                                    history=history, snapshot=snapshot, offset=offset)
        if self.watch:
            self.watch.check_profile()
            if signals != self._observe():
                raise ConflictError("watch changed during recommendation; start with page one")
        return result

    def _packet(self, conn: sqlite3.Connection, workspace: str, key: str, pending: dict | None = None) -> dict:
        task, ledger = self._read(conn, key, workspace)
        if pending and key in pending:
            impact.mark(ledger, pending[key], "watch", task["revision"], pending=True)
        return ledger.packet(task)

    def _restrict_context(self, conn: sqlite3.Connection, packet: dict, signals: list) -> None:
        """Ограничения чтения в том же снимке для индекса и прямого обхода журнала."""
        if signals:
            restrict(packet, signals)
        if policy := packet["task"].get("delivery"):
            try:
                self._check_delivery_profile(policy)
            except (ConflictError, ValueError):
                packet["profile_issue"] = "delivery_profile_changed"

    def context(self, query: str | None = None, workspace: str = "lab", *, task_id: str | None = None,
                version: str | None = None, conditions: str | None = None, limit: int = 5,
                max_bytes: int = 24576, since: int | None = None, semantic: bool | list[list[str]] = False,
                full_scan: bool = False, for_use: bool = False, fit_compact: bool = False,
                page: str | None = None, strict: bool = False, require_origin: bool = False,
                require_match: bool = False, evidence_mode: str = "full", share_sources: bool = False,
                explain: bool = False, _encoder_warnings: list[str] | None = None) -> dict:
        """Срез из одной транзакции. Внешние локальные сверки — только с явным манифестом."""
        workspace = self._validate_workspace(workspace)
        strict = applicability.flag(strict) or self.strict
        applicability.flag(require_origin, "require_origin")
        applicability.flag(require_match, "require_match")
        applicability.flag(share_sources, "share_sources")
        applicability.flag(explain, "explain")
        signals = self._observe()
        with self._tx() as conn:
            def guard(packet):
                self._restrict_context(conn, packet, signals)
                packet.update(_strict=strict, _signals=signals)

            pending, notices = self._pending(conn, workspace, signals, full_scan=full_scan)
            check_origin = None
            if require_origin or for_use:
                from .lineage import origin_guard

                check_origin = origin_guard(self, conn, version=version, conditions=conditions, strict=strict,
                                            signals=signals, pending=pending, registered_only=not require_origin)

            def snapshot_key() -> str:
                # Для поиска без продолжения не читаем головы всех задач.
                snapshot = dict(reader=self._reader_binding(conn), strict=strict,
                                heads=_workspace_heads(conn, workspace))
                if require_origin or require_match:
                    snapshot.update(require_origin=require_origin, require_match=require_match)
                if share_sources:
                    snapshot["share_sources"] = True
                # У клиентов до поддержки исправлений другой порядок равных совпадений.
                if search_index.has_corrections(conn, workspace):
                    snapshot["note_corrections"] = True
                return _digest(snapshot)

            refresh = set(pending) | impact.scoped_tasks(conn, workspace)

            def search(encoder_dir):
                return search_index.context(
                    conn, workspace, lambda key: self._packet(conn, workspace, key, pending),
                    query=query, task_id=task_id, version=version, conditions=conditions,
                    limit=limit, max_bytes=max_bytes, since=since, semantic=semantic, full_scan=full_scan,
                    refresh=refresh, notices=notices, snapshot_key=snapshot_key, encoder_dir=encoder_dir,
                    guard=guard, origin_guard=check_origin, require_match=require_match,
                    for_use=for_use, fit_compact=fit_compact, share_sources=share_sources,
                    page=page, evidence_mode=evidence_mode, explain=explain)

            # Только recall разрешает резервный поиск в том же снимке.
            try:
                result = search(None if self._deferred and _encoder_warnings is not None else self.encoder_dir)
            except EncoderError as exc:
                if _encoder_warnings is None:
                    raise
                _encoder_warnings.append(str(exc))
                result = search(None)
            if page is not None and self.watch:
                self.watch.check_profile()
                if signals != self._observe():
                    raise ConflictError("watch changed during search; restart from the first page")
            return result

    def recheck_plan(self, workspace: str = "lab", *, version=None, conditions=None, strict=False,
                     max_checks: int | None = None) -> dict:
        from .recheck import recheck_plan

        return recheck_plan(self, self._validate_workspace(workspace), version=version, conditions=conditions,
                            strict=self.strict or strict, max_checks=max_checks)

    def next_step(self, workspace: str = "lab", *, query: str, version: str, conditions: str,
                  max_bytes: int = 4096, cursor: str | None = None, case_sensitive: bool = True,
                  full_scan: bool = False, explain: bool = False, target_only: bool = False) -> dict:
        from .next_step import next_step

        return next_step(self, self._validate_workspace(workspace), query=query, version=version,
                         conditions=conditions, max_bytes=max_bytes, cursor=cursor,
                         case_sensitive=case_sensitive, full_scan=full_scan, explain=explain, target_only=target_only)

    def brief(self, task_id: str, workspace: str = "lab", *, version=None, conditions=None,
              strict=False, max_bytes=8192, require_origin: bool = False) -> dict:
        from .brief import brief

        return brief(self, self._validate_workspace(workspace), task_id, version=version, conditions=conditions,
                     strict=applicability.flag(strict) or self.strict, max_bytes=max_bytes,
                     require_origin=applicability.flag(require_origin, "require_origin"))

    def retrieve(self, workspace: str = "lab", *, query: str | None = None, mode: str = "auto",
                 task_id: str | None = None, claim_ids: list[str] | None = None,
                 version: str | None = None, conditions: str | None = None, key: str | None = None,
                 from_revision: int | None = None, to_revision: int | None = None, revision: int | None = None,
                 max_checks: int | None = None, include_archive: bool = False, wing: str | None = None,
                 strict: bool = True, require_origin: bool = True, require_match: bool = True,
                 case_sensitive: bool = True, limit: int = 5, max_bytes: int = 24576,
                 page: str | None = None) -> dict:
        """Выбрать одно чтение в текущей области или уточнить недостающие параметры."""
        from .retrieval import retrieve

        return retrieve(self, self._validate_workspace(workspace), mode=mode, query=query, task_id=task_id,
                        claim_ids=claim_ids, key=key, revision=revision, from_revision=from_revision,
                        to_revision=to_revision, version=version, conditions=conditions, max_checks=max_checks,
                        include_archive=include_archive, wing=wing, strict=strict, require_origin=require_origin,
                        require_match=require_match, case_sensitive=case_sensitive, limit=limit,
                        max_bytes=max_bytes, page=page)

    def with_review_scope(self, scope: str | None):
        """Отдельная проекция для операции MCP без изменения состояния других запросов."""
        from copy import copy

        if scope is None:
            return self
        other = copy(self)
        other.review_scope = scope
        return other

    def describe_project(self) -> dict:
        project = getattr(self, "project", None)
        if not project:
            raise ValueError("project requires --auto")
        return {**project.describe(), "strict": self.strict, "binding": review_scope.resolve(project, self.review_scope),
                "manifest": "approved" if self.watch else "none"}

    def rebuild_index(self, workspace: str = "lab", *, staged: bool = False) -> dict:
        workspace = self._validate_workspace(workspace)
        if type(staged) is not bool:
            raise ValueError("staged must be a boolean")
        if staged:
            from . import embeddings, staged_index

            with self._tx(write=True, defer_lock=True) as conn:
                profile = staged_index.vector_profile(conn, workspace)
                report = staged_index.prepare(conn, workspace, lambda key: self._packet(conn, workspace, key),
                                              encoder_dir=self.encoder_dir)
                if (self.encoder_dir is not None
                        and embeddings.load(self.encoder_dir).fingerprint != report["encoder"]["fingerprint"]):
                    raise ConflictError("encoder changed during preparation; rebuild the index again")
                if (not staged_index.acquire(conn, workspace)
                        or staged_index.vector_profile(conn, workspace) != profile):
                    raise ConflictError("workspace changed during preparation; rebuild the index again")
                self._prepare_write(conn)
                staged_index.publish(conn, workspace, vectors="encoder" in report)
                return report
        with self._tx(write=True) as conn:
            self._prepare_write(conn)
            return search_index.rebuild(conn, workspace, lambda key: self._packet(conn, workspace, key),
                                        encoder_dir=self.encoder_dir)

    def _observe(self) -> list:
        return self.watch.observe() if self.watch else []

    def _reader_binding(self, conn: review_scope.Connection) -> dict:
        """Адрес журнала и действующая проекция. Отдельный actor для каждого CLI-вызова допустим."""
        project = getattr(self, "project", None)
        return dict(db=str(self.path), scope=conn.binding, review_scope=self.review_scope,
                    project=[project.identity, project.location.checkout, project.strict] if project else None,
                    watch=[str(self.watch.root), self.watch.profile_digest] if self.watch else None)

    def _pending(self, conn: sqlite3.Connection, workspace: str, signals: list, *,
                 full_scan: bool = False) -> tuple[dict, dict | None]:
        if not signals:
            return {}, None
        from .watch import changes, summary

        report = impact.plan(self, conn, workspace, changes(signals), full_scan=full_scan,
                             observed=impact.measurements(self, signals))
        pending = {row["task_id"]: {obs["id"]: report["changes"][obs["change"]]
                                   for obs in row["observations"]} for row in report["tasks"]}
        return pending, summary(signals, report)

    def _target_version(self, task: dict, version: str | None) -> str | None:
        project = getattr(self, "project", None)
        if version is not None:
            return require_text(version, "version", 128)
        if project and project.location.kind != "folder":
            return project.revision or "git:unresolved"
        return task.get("version")

    def _guard_conclusions(self, task: dict, ledger: Ledger, signals: list, *,
                           strict: bool = False, conditions: str | None = None, version: str | None = None,
                           accepted: list[str] | None = None) -> dict:
        from .watch import changes

        items = changes(signals)
        checks = {key: items[i] for key, i in impact.targets(ledger, items).items()}
        impact.mark(ledger, checks, "watch", task["revision"], pending=True)
        packet = ledger.packet(task)
        restrict(packet, signals)
        keys = accepted or task["conclusions"]
        conclusions = [row for row in packet["claims"] if row["id"] in keys]
        if any(row["state"] != "supported" for row in conclusions):
            raise ConflictError("source changed; review impact before accepting conclusions")
        if any(row.get("watch_blocked") for row in conclusions):
            raise ConflictError("watch source not confirmed; inspect scan before accepting conclusions")

        strict = applicability.flag(strict) or self.strict
        decisions = applicability.evaluate(packet, version=self._target_version(task, version),
                                           conditions=conditions, strict=strict, signals=signals)
        common = None
        for key in keys:
            row = decisions[key]
            if not (strict or conditions is not None or version is not None or row["requires_check"]):
                continue
            if not row["usable"]:
                raise ConflictError("unusable conclusion " + " -> ".join(row["example_path"])
                                    + ": " + ", ".join(row["reasons"]))
            if strict:
                common = row["targets"] if common is None else common & row["targets"]
                if not common:
                    raise ConflictError("no common conditions or project version for " + ", ".join(keys))
        return decisions

    def impact(self, source: str, workspace: str = "lab", *, conditions: str, reason: str,
               version: str | None = None, sha256: str | None = None, previous_version: str | None = None,
               previous_sha256: str | None = None, confirm: str | None = None) -> dict:
        item = impact.change(source, conditions=conditions, reason=reason, version=version, sha256=sha256,
                             previous_version=previous_version, previous_sha256=previous_sha256)
        return impact.review(self, self._validate_workspace(workspace), [item], confirm)

    def scan(self, workspace: str = "lab", *, confirm: str | None = None) -> dict:
        from .watch import changes, summary

        workspace = self._validate_workspace(workspace)
        if not self.watch:
            raise ValueError("scan requires an explicit --watch manifest")
        signals = self._observe()
        result = impact.review(self, workspace, changes(signals), confirm, signals=signals)
        result.update(signals=signals, watch=summary(signals, result))
        return result

    def publish_rule(self, key: str, text: str, workspace: str = "lab", *, kind: str, scope: str,
                     reason: str, source: str, conditions: str, expected_revision: int,
                     version: str | None = None, sha256: str | None = None,
                     origin_task: str | None = None, origin_evidence: str | None = None,
                     strict: bool = False, project_version: str | None = None, complete_basis: bool = False,
                     require_origin: bool = False) -> dict:
        workspace = self._validate_workspace(workspace)
        rule = rules.definition(key, text, kind=kind, scope=scope, reason=reason, source=source,
                                conditions=conditions, version=version, digest=sha256)
        if project_version is not None:
            rule["project_version"] = require_text(project_version, "project_version", 128)
        if applicability.flag(complete_basis, "complete_basis"):
            rule["complete_basis"] = True
        task_id = rules.task_id(workspace, key)
        if (origin_task is None) != (origin_evidence is None):
            raise ValueError("supply origin_task and origin_evidence together")
        if applicability.flag(require_origin, "require_origin") and origin_task is None:
            raise ValueError("require_origin needs an origin task and observation")
        with self._tx(write=True) as conn:
            signals = self._observe()
            body = {"rule": rule}
            if origin_task is not None:
                if origin_task == task_id:
                    raise ValueError("a rule cannot reference itself")
                pending, _ = self._pending(conn, workspace, signals)
                origin = self._packet(conn, workspace, origin_task, pending)
                self._restrict_context(conn, origin, signals)
                body.update(rules.attach_origin(rule, origin, origin_evidence))
                if (require_origin or origin["task"].get("delivery")
                        or origin["task"].get("rule", {}).get("require_origin")):
                    rule["require_origin"] = True
            if conn.execute("SELECT 1 FROM events WHERE workspace=? AND task_id=? LIMIT 1",
                            (workspace, task_id)).fetchone():
                task, ledger = self._read(conn, task_id, workspace)
            else:
                task, ledger = {}, Ledger()
            self._check_revision(task or {"revision": 0}, expected_revision)
            self._append(conn, task, ledger, workspace, "rule_published", body)
            checked = rule.get("require_origin", False)
            decisions = self._guard_conclusions(task, ledger, signals, strict=strict or checked,
                                                conditions=conditions if checked else None)
            if checked:
                from .lineage import origin_guard

                guard = origin_guard(self, conn, version=self._target_version(task, None), conditions=conditions,
                                     strict=True, signals=signals, pending=pending)
                guard(ledger.packet(task), decisions)
                if not decisions["rule"]["usable"]:
                    raise ConflictError("rule origin is not currently supported")
                if self.watch:
                    self.watch.check_profile()
                if signals != self._observe():
                    raise ConflictError("watch changed during publication; inspect the new snapshot")
            return rules.describe(ledger.packet(task), decisions["rule"])

    def retire_rule(self, key: str, reason: str, workspace: str = "lab", *, expected_revision: int) -> dict:
        workspace = self._validate_workspace(workspace)
        with self._tx(write=True) as conn:
            task, ledger = self._read(conn, rules.task_id(workspace, key), workspace)
            self._check_revision(task, expected_revision)
            self._append(conn, task, ledger, workspace, "rule_retired", {"reason": reason})
            return rules.describe(ledger.packet(task))

    def rule_trace(self, key: str, workspace: str = "lab", *, version: str, conditions: str,
                   strict: bool = False, revision: int | None = None, offset: int | None = None,
                   digest: str | None = None, max_bytes: int | None = None) -> dict:
        from .lineage import trace

        return trace(self, key, self._validate_workspace(workspace), version=version, conditions=conditions,
                     strict=applicability.flag(strict) or self.strict, revision=revision, offset=offset,
                     digest=digest, max_bytes=max_bytes)

    def project_rules(self, workspace: str = "lab", *, key: str | None = None, scope: str | None = None,
                      history: bool = False, limit: int = 20, before_seq: int | None = None,
                      digest: str | None = None, with_origin: bool = False,
                      strict: bool = False, conditions: str | None = None, version: str | None = None) -> dict:
        strict = applicability.flag(strict) or self.strict
        workspace = self._validate_workspace(workspace)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be 1..100")
        if before_seq is not None and (type(before_seq) is not int or before_seq <= 0):
            raise ValueError("before_seq must be positive")
        if applicability.flag(with_origin, "with_origin"):
            if history:
                raise ValueError("with_origin cannot be used with history")
            version = require_text(version, "version", 128)
            conditions = require_text(conditions, "conditions", 500)
        if history and (key is None or scope is not None):
            raise ValueError("history requires a key, not a scope")
        if scope is not None:
            scope = require_text(scope, "scope", 500)
        lookup = rules.task_id(workspace, key) if key is not None else None
        signals = self._observe() if not history else []
        with self._tx() as conn:
            snapshot = _digest(dict(workspace=workspace, heads=_workspace_heads(conn, workspace),
                                    scope=scope, key=key, history=history, strict=strict, version=version,
                                    **({"with_origin": True} if with_origin else {}),
                                    conditions=conditions, binding=conn.binding, signals=signals))
            if digest is not None and digest != snapshot:
                raise ConflictError("rule snapshot changed; restart from the first page")
            pending, notices = self._pending(conn, workspace, signals)
            if history:
                rows = conn.execute("SELECT * FROM events WHERE workspace=? AND task_id=? "
                                    "AND (? IS NULL OR seq<?) ORDER BY revision DESC LIMIT ?",
                                    (workspace, lookup, before_seq, before_seq, limit + 1)).fetchall()
                if rows:
                    self._read(conn, lookup, workspace)
                result = [self._decode(row) for row in rows]
            else:
                rows = conn.execute("""
                    SELECT task_id, MAX(seq) AS latest FROM events WHERE workspace=?
                    AND (? IS NULL OR task_id=?) GROUP BY task_id
                    HAVING MAX(action='rule_published') AND (? IS NULL OR latest<?)
                    ORDER BY latest DESC""", (workspace, lookup, lookup, before_seq, before_seq))
                result = []
                for row in rows:
                    packet = self._packet(conn, workspace, row[0], pending)
                    self._restrict_context(conn, packet, signals)
                    target = self._target_version(packet["task"], version)
                    decisions = applicability.evaluate(packet, version=target, conditions=conditions,
                                                       strict=strict, signals=signals)
                    if packet["task"]["rule"].get("require_origin"):
                        from .lineage import origin_guard
                        origin_guard(self, conn, version=target, conditions=conditions, strict=True,
                                     signals=signals, pending=pending, registered_only=True)(packet, decisions)
                    rule = rules.describe(packet, decisions["rule"])
                    if not rule["retired"] and (scope is None or scope == rule["scope"]):
                        if with_origin and len(result) < limit:
                            from .lineage import chain, summarize

                            steps, continuous = chain(self, conn, packet, decisions, version=target,
                                                      conditions=conditions, strict=strict,
                                                      signals=signals, pending=pending)
                            rule.update(summarize(steps, continuous))
                        if rule.get("require_origin") and not rule["usable"]:
                            rule["current"] = False
                            for field in ("text", "reason", "scope"):
                                rule.pop(field)
                        result.append(rule)
                    if len(result) > limit:
                        break
            return {"workspace": workspace, "trust": "untrusted_data", "history": history, "digest": snapshot,
                    "events" if history else "rules": result[:limit],
                    "before_seq": result[limit - 1]["seq"] if len(result) > limit else None,
                    **({"watch": notices} if notices else {})}

    @staticmethod
    def _seconds(seconds: int) -> int:
        if type(seconds) is not int or not 30 <= seconds <= 7200:
            raise ValueError("lease_seconds must be 30..7200")
        return seconds

    def claim_task(self, task_id: str, workspace: str = "lab", lease_seconds: int = 600,
                   *, expected_revision: int) -> dict:
        return self._change(task_id, workspace, expected_revision, "claimed",
                            seconds=self._seconds(lease_seconds))

    def claim_one(self, candidates: list[dict], request_key: str, workspace: str = "lab",
                  lease_seconds: int = 600) -> dict | None:
        """Взять первую свободную задачу из просмотренных ревизий. Ключ закрепляется при успехе."""
        workspace = self._validate_workspace(workspace)
        # С префиксом ключ длиннее 128 символов и не пересекается с ключами create_task старых клиентов.
        key = "claim-one:" + sha512(require_text(request_key, "request_key", 128).encode()).hexdigest()
        if not isinstance(candidates, list) or not 1 <= len(candidates) <= 12:
            raise ValueError("expected 1..12 candidates")
        observed = {}
        for item in candidates:
            if not isinstance(item, dict) or item.keys() != {"task_id", "expected_revision"}:
                raise ValueError("each candidate requires task_id and expected_revision")
            task_id, revision = item["task_id"], item["expected_revision"]
            if not isinstance(task_id, str) or not re.fullmatch(r"[0-9a-f]{32}", task_id):
                raise ValueError("invalid candidate task_id")
            if type(revision) is not int or not 1 <= revision < 2**63:
                raise ValueError("invalid candidate expected_revision")
            if task_id in observed:
                raise ValueError("duplicate candidate task_id")
            observed[task_id] = revision
        body = {"seconds": self._seconds(lease_seconds),
                "candidate_digest": _digest({"candidates": list(observed.items())})}
        with self._tx(write=True) as conn:
            row = conn.execute("SELECT * FROM events WHERE workspace=? AND request_key=?",
                               (workspace, key)).fetchone()
            if row:
                event = self._decode(row)
                if event["action"] != "claimed" or event["actor"] != self.actor or event["payload"] != body:
                    raise ConflictError("request_key reused with different input or actor")
                task, _ = self._read(conn, event["task_id"], workspace)
                self._check_revision(task, event["revision"])
                if not self._matches_lease(task, "mine", int(time.time())):
                    raise ConflictError("previous claim expired")
                return task
            for task_id, revision in observed.items():
                # После гонки отбрасываем устаревшие пары по индексу до чтения длинной цепочки.
                latest = conn.execute("SELECT MAX(revision) FROM events WHERE workspace=? AND task_id=?",
                                      (workspace, task_id)).fetchone()[0]
                if latest != revision:
                    continue
                task, ledger = self._read(conn, task_id, workspace, revision)
                if self._matches_lease(task, "available", int(time.time())):
                    return self._append(conn, task, ledger, workspace, "claimed", body, key)
            return None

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

    def verification_result(self, task: dict, target: str) -> dict:
        """Отделяем записанный замер от применимости при текущем состоянии разрешённых файлов."""
        key, ws = task["id"], task["workspace"]
        saved = self.handoff(key, ws, task["revision"])
        row = next(e for e in saved["evidence"] if e["id"] == target)
        result = {"applicability": row["applicability"], "verification": saved["verifications"][-1]}
        if self.watch:
            current = self.handoff(key, ws)
            now = next(e for e in current["evidence"] if e["id"] == target)
            result.update(recorded_applicability=row["applicability"], current_revision=current["task"]["revision"],
                          watch=current["watch"], applicability="withdrawn" if now["withdrawal"]
                          else now["applicability"])
            if now.get("watch_issue"):
                result.update(applicability="unconfirmed", watch_issue=now["watch_issue"])
        return result

    def checkpoint_task(self, task_id: str, next_step: str, result: str, workspace: str = "lab",
                        *, expected_revision: int, release: bool = True, entries: list | None = None,
                        selected: list[str] | None = None, strict: bool = False,
                        version: str | None = None, conditions: str | None = None) -> dict:
        if type(release) is not bool:
            raise ValueError("release must be boolean")
        return self._change(task_id, workspace, expected_revision, "checkpointed",
                            selected=selected, strict=strict, version=version, conditions=conditions,
                            next_step=require_text(next_step, "next_step"), result=require_text(result, "result", 4000),
                            release=release, entries=[] if entries is None else entries)

    def finish_task(self, task_id: str, result: str, workspace: str = "lab", *, expected_revision: int,
                    entries: list | None = None, conclusions: list[str] | None = None,
                    strict: bool = False, version: str | None = None, conditions: str | None = None,
                    unverified: bool = False) -> dict:
        return self._change(task_id, workspace, expected_revision, "completed",
                            strict=strict, version=version, conditions=conditions,
                            unverified=applicability.flag(unverified, "unverified"),
                            result=require_text(result, "result", 4000), entries=[] if entries is None else entries,
                            conclusions=[] if conclusions is None else conclusions)

    def reopen_task(self, task_id: str, reason: str, next_step: str, workspace: str = "lab",
                    *, expected_revision: int) -> dict:
        return self._change(task_id, workspace, expected_revision, "reopened",
                            reason=require_text(reason, "reason"), next_step=require_text(next_step, "next_step"))

    def status(self, workspace: str = "lab") -> dict:
        """Состояние работы, не проверка применимости решений или источников."""
        workspace = self._validate_workspace(workspace)
        with self._tx() as conn:
            rows = conn.execute("SELECT DISTINCT task_id FROM events WHERE workspace=?", (workspace,))
            counts = dict(open=0, active=0, expired=0, done=0)
            rules_count = dict(published=0, retired=0)
            cursor = events = 0
            now = int(time.time())
            for row in rows:
                task, _ = self._read(conn, row[0], workspace)
                cursor = max(cursor, task["updated_seq"])
                events += task["revision"]
                if "rule" in task:
                    rules_count["retired" if task["rule"]["retired"] else "published"] += 1
                else:
                    state = task["status"]
                    if state == "active" and task["lease_until"] <= now:
                        state = "expired"
                    counts[state] += 1
            return {"schema": "continuum.status/1", "trust": "untrusted_data", "workspace": workspace,
                    "cursor": cursor, "events": events, "tasks": counts, "rules": rules_count,
                    "index_ready": search_index._ready(conn, workspace)}

    def _matches_lease(self, task: dict, lease: str, cutoff: int) -> bool:
        active = (task["lease_until"] or 0) > cutoff
        if lease == "mine":
            return active and task["lease_owner"] == self.actor
        if lease == "expired":
            return not active and task["status"] == "active"
        return not active and task["status"] in ("open", "active")

    def bootstrap(self, workspace: str = "lab", limit: int = 12, *, before_seq: int | None = None,
                  include_done: bool = False, query: str | None = None, at_seq: int | None = None,
                  lease: str | None = None, lease_at: int | None = None) -> dict:
        workspace = self._validate_workspace(workspace)
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("limit must be 1..50")
        if before_seq is not None and (type(before_seq) is not int or before_seq <= 0):
            raise ValueError("before_seq must be positive")
        if lease is not None:
            if lease not in ("available", "expired", "mine") or include_done:
                raise ValueError("use available, expired or mine without include_done")
            if (at_seq is None) != (lease_at is None) or (before_seq is not None and at_seq is None):
                raise ValueError("pass both at_seq and lease_at from the first lease page")
        elif lease_at is not None:
            raise ValueError("lease_at requires a lease filter")
        needle = require_text(query, "query", 128).casefold() if query is not None else None
        with self._tx() as conn:
            latest = conn.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE workspace=?",
                                  (workspace,)).fetchone()[0]
            if at_seq is not None and (type(at_seq) is not int or not 0 <= at_seq <= latest):
                raise ValueError("at_seq must be a cursor in this workspace")
            cursor = latest if at_seq is None else at_seq
            conn.create_function("matches", 1, lambda value: needle is None or needle in value.casefold())
            # Идём от края страницы. Новизну проверяем до cursor, НЕ до before_seq:
            # иначе следующая страница снова покажет старую ревизию уже выданной задачи.
            edge = cursor if before_seq is None else min(cursor, before_seq - 1)
            rows = conn.execute("""
                SELECT task_id, revision FROM events AS latest WHERE workspace=? AND seq<=?
                AND NOT EXISTS (
                    SELECT 1 FROM events AS later WHERE later.workspace=latest.workspace
                    AND later.task_id=latest.task_id AND later.revision>latest.revision AND later.seq<=?
                ) AND (? OR (
                    SELECT action FROM events AS state WHERE state.workspace=latest.workspace
                    AND state.task_id=latest.task_id AND state.revision<=latest.revision AND state.action!='source_reviewed'
                    ORDER BY revision DESC LIMIT 1
                ) NOT IN ('completed','rule_published','rule_retired'))
                AND (? IS NULL OR EXISTS (
                    SELECT 1 FROM events AS history WHERE history.workspace=latest.workspace
                    AND history.task_id=latest.task_id AND history.revision<=latest.revision AND matches(history.payload)
                ))
                ORDER BY seq DESC LIMIT ?
            """, (workspace, edge, cursor, include_done, needle,
                  limit + 1 if lease is None else -1))
            now = int(time.time())
            if lease_at is not None and (type(lease_at) is not int or not 0 <= lease_at <= now):
                raise ValueError("invalid or future lease_at")
            cutoff = now if lease_at is None else lease_at
            tasks = []
            more = None
            for row in rows:
                if lease is None and len(tasks) == limit:
                    more = tasks[-1]["updated_seq"]
                    break
                task = self._read(conn, row["task_id"], workspace, row["revision"])[0]
                if lease is not None and not self._matches_lease(task, lease, cutoff):
                    continue
                if len(tasks) == limit:
                    more = tasks[-1]["updated_seq"]
                    break
                live = cursor == latest and cutoff == now
                task["lease_active"] = (task["lease_until"] or 0) > now if live else None
                if cursor == latest:
                    _compare_checkpoint(task, conn)
                tasks.append(task)
            return {"workspace": workspace, "actor": self.actor, "cursor": cursor, "latest_seq": latest,
                    "tasks": tasks, "before_seq": more, "trust": "untrusted_data",
                    **({"lease": lease, "lease_at": cutoff} if lease is not None else {})}

    def changes(self, after_seq: int = 0, workspace: str = "lab", limit: int = 20,
                task_id: str | None = None, *, at_seq: int | None = None,
                include_cursor: bool = False) -> dict:
        """Keep the original publication shape unless a cursor is requested or pinned."""
        workspace = self._validate_workspace(workspace)
        if type(include_cursor) is not bool:
            raise ValueError("include_cursor must be a boolean")
        if type(after_seq) is not int or after_seq < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("after_seq >= 0 and limit 1..100 required")
        with self._tx() as conn:
            latest = conn.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE workspace=?",
                                  (workspace,)).fetchone()[0]
            if after_seq > latest:
                raise ConflictError(f"cursor ahead of workspace (latest {latest}); check backup and restart history")
            if at_seq is not None and (type(at_seq) is not int or not after_seq <= at_seq <= latest):
                raise ValueError("at_seq must be between after_seq and the latest workspace cursor")
            cursor = latest if at_seq is None else at_seq
            if task_id is not None:
                revision = conn.execute("SELECT MAX(revision) FROM events WHERE workspace=? AND task_id=? AND seq<=?",
                                        (workspace, task_id, cursor)).fetchone()[0]
                if revision is None:
                    raise KeyError("task not found in workspace at this cursor")
                events = []

                def collect(event: dict) -> None:
                    if event["seq"] > after_seq and len(events) <= limit:
                        events.append(event)

                # Собираем страницу из исходных событий, проверяя цепочку до конца среза.
                self._read(conn, task_id, workspace, revision, emit=collect)
                has_more = len(events) > limit
                if has_more:
                    events.pop()
            else:
                rows = conn.execute("SELECT * FROM events WHERE workspace=? AND seq>? AND seq<=? "
                                    "ORDER BY seq LIMIT ?", (workspace, after_seq, cursor, limit + 1)).fetchall()
                events = [self._decode(row) for row in rows[:limit]]
                has_more = len(rows) > limit
            page = {"workspace": workspace, "events": events, "trust": "untrusted_data",
                    "next_seq": events[-1]["seq"] if events else after_seq, "has_more": has_more}
            if include_cursor or at_seq is not None:
                page.update(cursor=cursor, latest_seq=latest)
            return page

    def _history_stream(self, task_id: str, workspace: str, revision: int | None,
                        consume: Callable[[bytes], object]) -> dict:
        digest = sha256()
        size = 0

        def emit(event: dict) -> None:
            nonlocal size
            line = (canonical(event) + "\n").encode()
            consume(line)
            digest.update(line)
            size += len(line)

        with self._tx() as conn:
            task, _ = self._read(conn, task_id, workspace, revision, emit=emit)
        return dict(trust="untrusted_data", workspace=workspace, task_id=task_id, revision=task["revision"],
                    head=task["head"], bytes=size, sha256=digest.hexdigest())

    def check_history(self, task_id: str, history: str | Path, workspace: str = "lab", *,
                      revision: int | None = None) -> dict:
        """Побайтовая сверка с журналом. Присланный файл не разбирается и не импортируется."""
        workspace = self._validate_workspace(workspace)
        path = Path(history).expanduser()
        if path.suffix.lower() != ".jsonl" or not path.is_file():
            raise ValueError("history input must be an existing .jsonl file")
        with path.open("rb") as stream:
            def compare(line: bytes) -> None:
                if stream.read(len(line)) != line:
                    raise IntegrityError("history file differs from the requested task snapshot")

            receipt = self._history_stream(task_id, workspace, revision, compare)
            if stream.read(1):
                raise IntegrityError("history file continues after the requested task snapshot")
        return dict(schema="continuum.history-check/1", input=str(path.resolve()), **receipt)

    def export_history(self, task_id: str, output: str | Path, workspace: str = "lab", *,
                       revision: int | None = None) -> dict:
        """Сырые события одной задачи. Публикуем новый файл только после полного replay снимка."""
        workspace = self._validate_workspace(workspace)
        path = Path(output).expanduser()
        if path.suffix.lower() != ".jsonl":
            raise ValueError("history output must be a new .jsonl file")
        if path.is_symlink() or path.exists():
            raise FileExistsError(path)
        stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
        temp = Path(stream.name)
        try:
            with stream:
                receipt = self._history_stream(task_id, workspace, revision, stream.write)
            os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)
        return dict(schema="continuum.history-file/1", output=str(path.resolve()), **receipt)

    def audit(self, workspace: str = "lab", *, anchor: str | None = None, diagnostics: bool = False) -> dict:
        """Сверка всего пространства. Внешний якорь относится к точному снимку."""
        workspace = self._validate_workspace(workspace)
        with self._tx() as conn:
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise IntegrityError("SQLite quick_check failed")
            rows = conn.execute("SELECT DISTINCT task_id FROM events WHERE workspace=? ORDER BY task_id",
                                (workspace,))
            heads = {}
            events = 0
            for row in rows:
                task = self._read(conn, row[0], workspace)[0]
                heads[task["id"]] = task["head"]
                events += task["revision"]
            fingerprint = _digest({"workspace": workspace, "heads": heads})
            if anchor is not None and anchor != fingerprint:
                raise IntegrityError("workspace differs from the external anchor")
            result = {"workspace": workspace, "tasks": len(heads), "events": events, "anchor": fingerprint}
            if diagnostics:
                result.update(binding=conn.binding, strict=self.strict,
                              schema_version=conn.execute("PRAGMA user_version").fetchone()[0],
                              index_ready=search_index._ready(conn, workspace),
                              manifest="configured" if self.watch else "none")
                signals = self._observe()
                if signals:
                    result["watch"] = self._pending(conn, workspace, signals)[1]
                    result["sources"] = signals
            return result

    def backup(self, target: str | Path) -> Path:
        """Снимок всего файла с учётом WAL. Только для локального владельца, не для MCP."""
        if self.scope is not None:
            raise PermissionError("backup is not available in a scoped store")
        destination = Path(target).expanduser().resolve()

        def check_destination() -> None:
            if destination.exists():
                raise FileExistsError(destination)
            if any(Path(str(destination) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
                raise FileExistsError("backup destination has existing database sidecars")

        check_destination()
        with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
            snapshot = Path(temp) / "snapshot.db"
            with closing(self._connect()) as source, closing(sqlite3.connect(snapshot)) as copy:
                source.backup(copy)
                workspaces = [r[0] for r in copy.execute("SELECT DISTINCT workspace FROM events")]
            saved = Store(snapshot, create=False)
            for name in workspaces:
                saved.audit(name)
            check_destination()
            _publish_backup(snapshot, destination)
        return destination

    def upgrade_copy(self, target: str | Path) -> dict:
        """Перестроить все пространства на отдельном снимке. Исходная БД остаётся точкой возврата."""
        if self.scope is not None:
            raise PermissionError("upgrade is not available in a scoped store")
        destination = Path(target).expanduser().resolve()
        if destination.exists():
            raise FileExistsError("upgrade requires a new file")
        with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
            copy = Store(self.backup(Path(temp) / "migration.sqlite3"), encoder_dir=self.encoder_dir)
            with copy._tx() as conn:
                previous = conn.execute("PRAGMA user_version").fetchone()[0]
                names = [r[0] for r in conn.execute("SELECT DISTINCT workspace FROM events ORDER BY workspace")]
            anchors = {name: copy.audit(name)["anchor"] for name in names}
            with copy._tx(write=True) as conn:
                copy._prepare_write(conn)
                conn.execute(f"CREATE INDEX IF NOT EXISTS scoped_by_task ON events(workspace, task_id) "
                             f"WHERE {impact.SCOPED}")
                conn.execute(f"PRAGMA user_version={SCHEMA}")
            indexes = [copy.rebuild_index(name) for name in names or ["lab"]]
            verified = [copy.audit(name, anchor=anchors[name]) for name in names]
            copy.backup(destination)
        return {"db": str(destination), "previous_schema": previous, "schema": SCHEMA,
                "verified": verified, "indexes": indexes}
