"""Короткие заметки и поиск по текущему проекту поверх того же журнала задач."""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path
import re
import sqlite3

from .applicability import flag
from .embeddings import EncoderError
from .ledger import Ledger, canonical, require_text
from .privacy import contains_secret
from .projects import Project
from .store import ConflictError, IntegrityError, Store

_COMMIT = re.compile(r"[a-fA-F0-9]{40}(?:[a-fA-F0-9]{24})?")


def _note_key(task: dict, entries: list) -> str:
    return "memory:" + sha256(canonical([task, entries]).encode()).hexdigest()


def _check_private(value: object) -> None:
    if isinstance(value, str) and contains_secret(value):
        raise ValueError("possible sensitive data: remove secrets before recording")
    if isinstance(value, dict):
        for part in value.values():
            _check_private(part)
    if isinstance(value, (list, tuple)):
        for part in value:
            _check_private(part)


class ProjectStore(Store):
    """Автоматическое пространство не принимает путь, workspace или watch из аргументов инструмента."""

    def __init__(self, project: Project, *, actor: str | None = None, encoder_dir: Path | None = None,
                 lazy: bool = True, review_scope: str | None = None, strict: bool = False):
        self.project = project
        project.check()
        super().__init__(project.db, actor=actor, scope=project.workspace, encoder_dir=encoder_dir, lazy=lazy,
                         review_scope=review_scope, strict=flag(strict) or project.strict)
        if project.watch:
            from .watch import Watch
            self.watch = Watch(project.watch, root=project.location.root)
        self._validate_workspace(project.workspace)

    def _check_workspace(self, db: sqlite3.Connection) -> None:
        if db.execute("SELECT 1 FROM events WHERE workspace<? OR workspace>? LIMIT 1",
                      (self.scope, self.scope)).fetchone():
            raise IntegrityError("project database belongs to another workspace; check the binding")

    @contextmanager
    def _tx(self, *, write: bool = False, defer_lock: bool = False):
        self.project.check()
        if not self._deferred and not self.path.is_file():
            raise IntegrityError("project database disappeared; reopen the session")
        with super()._tx(write=write, defer_lock=defer_lock) as db:
            self._check_workspace(db)
            yield db
            if defer_lock:
                # После подготовки сменился снимок. Повторяем проверку до COMMIT публикации.
                self.project.check()
                self._check_workspace(db)

    def _append(self, conn, task, ledger, workspace, action, payload, request_key=None):
        _check_private([self.actor, request_key, payload])
        return super()._append(conn, task, ledger, workspace, action, payload, request_key)

    def create_task(self, title, objective, next_step, workspace="lab", request_key=None, *, version=None,
                    related=None, complete_basis=False):
        if isinstance(request_key, str) and request_key.strip().startswith("memory:"):
            raise ValueError("reserved project memory key")
        if version is None:
            version = self.project.revision
        return super().create_task(title, objective, next_step, workspace, request_key,
                                   version=version, related=related, complete_basis=complete_basis)

    def context(self, query=None, workspace="lab", **kwargs):
        implicit_head = kwargs.get("for_use") and kwargs.get("version") is None and self.project.location.kind != "folder"
        if implicit_head:
            # Коммит — предохранитель, а не утверждение, что рабочее дерево чистое.
            head = self.project.revision
            kwargs["version"] = head or "git:unresolved"
        result = super().context(query, workspace, **kwargs)
        if implicit_head and self.project.revision != head:
            raise ConflictError("Git HEAD changed while reading context; retry the query")
        return result

    def _restrict_context(self, conn, packet, signals):
        super()._restrict_context(conn, packet, signals)
        if self.project.location.kind == "folder":
            return
        task = packet["task"]
        for obs in packet["evidence"]:
            # В 2.1.1 SHA с пробелами или верхним регистром мог получить чужой HEAD.
            if obs["id"] != "basis" or obs["revision"] != 3 or obs["claim"] != "note":
                continue
            if "project_version" in obs:
                continue
            version = obs.get("version", "")
            if not _COMMIT.fullmatch(version) or version.lower() == task.get("version"):
                continue
            if conn.execute("SELECT 1 FROM events WHERE workspace=? AND task_id=? AND revision=1 "
                            "AND request_key GLOB 'memory:*'", (self.scope, task["id"])).fetchone():
                obs["binding_conflict"] = True

    def _legacy_note(self, db: sqlite3.Connection, task: dict, entries: list, spelling: str) -> str | None:
        """При смене написания или промахе ключа сверяем исходные события, не текущие поля задачи."""
        matches, exact = [], []
        rows = db.execute("SELECT * FROM events WHERE workspace=? AND request_key GLOB 'memory:*' "
                          "AND revision=1 AND instr(payload, ?) ORDER BY seq",
                          (self.scope, '"title":' + canonical(task["title"])))
        for row in rows:
            original = self._decode(row)["payload"]
            if {**original, "version": task["version"]} != task:
                continue
            event = db.execute("SELECT * FROM events WHERE workspace=? AND task_id=? AND revision=3 "
                               "AND action='completed'", (self.scope, row["task_id"])).fetchone()
            if not event:
                continue
            old = self._decode(event)["payload"]["entries"]
            if len(old) != 2 or old[0] != entries[0] or _note_key(original, old) != row["request_key"]:
                continue
            recorded = old[1].get("version", "")
            if {**old[1], "version": recorded.lower()} == entries[1]:
                matches.append(row["task_id"])
                if recorded == spelling:
                    exact.append(row["task_id"])
        # У дублей из 2.1.1 могли быть разные отзывы. Не выбираем статус по порядку вставки.
        candidates = exact or matches
        if len(candidates) > 1:
            raise ConflictError("ambiguous legacy Git notes; check the original spelling and task history")
        return candidates[0] if candidates else None

    def remember(self, title: str, text: str, *, observation: str | None = None, source: str | None = None,
                 conditions: str | None = None, version: str | None = None, sha256_hex: str | None = None,
                 project_version: str | None = None, strict: bool = False, complete_basis: bool = False) -> dict:
        strict = flag(strict) or self.strict
        title = require_text(title, "title", 250)
        text = require_text(text, "text", 1500)
        entries = [{"kind": "claim", "id": "note", "text": text}]
        task_input = {"title": title, "objective": "Заметка проекта", "next_step": "Сверить основание"}
        measured = any(v is not None for v in (observation, source, conditions, version, sha256_hex))
        if project_version is not None:
            task_input["version"] = require_text(project_version, "project_version", 128)
        if flag(complete_basis, "complete_basis"):
            task_input["complete_basis"] = True
        commit_spelling = None
        if measured:
            if not (sha256_hex or version):
                raise ValueError("an observation needs a version or sha256")
            evidence = {"kind": "evidence", "id": "basis", "claim": "note", "stance": "supports",
                        "source": require_text(source, "source", 500),
                        "conditions": require_text(conditions, "conditions", 500),
                        "text": require_text(observation, "observation", 1500)}
            if project_version is not None:
                evidence["project_version"] = task_input["version"]
            if version is not None:
                supplied = version
                version = require_text(version, "version", 128)
                if project_version is None and self.project.location.kind != "folder" and _COMMIT.fullmatch(version):
                    # Идентификатор измеренного коммита важнее HEAD, даже если HEAD пока неизвестен.
                    commit_spelling = supplied
                    version = task_input["version"] = version.lower()
                evidence["version"] = version
            if sha256_hex is not None:
                evidence["sha256"] = sha256_hex
            entries.append(evidence)
            if "version" not in task_input and (revision := self.project.revision):
                task_input["version"] = revision
        _check_private([title, entries])
        key = _note_key(task_input, entries)
        ws = self.project.workspace
        with self._tx(write=True) as db:
            row = db.execute("SELECT task_id FROM events WHERE workspace=? AND request_key=?", (ws, key)).fetchone()
            prior = row[0] if row else None
            if commit_spelling is not None and (not prior or commit_spelling != version):
                prior = self._legacy_note(db, task_input, entries, commit_spelling.strip()) or prior
            if prior:
                task, ledger = self._read(db, prior, ws)
                # Повтор никогда не возрождает отозванное или устаревшее заключение.
                if "note" not in ledger.claims:
                    raise ConflictError("reserved project memory key is already in use")
            else:
                ledger = Ledger()
                task = self._append(db, {}, ledger, ws, "created", task_input, key)
                self._append(db, task, ledger, ws, "claimed", {"seconds": 600})
                self._append(db, task, ledger, ws, "completed", {
                    "entries": entries, "conclusions": ["note"] if measured else [],
                    "result": "Записано наблюдение" if measured else "Без доказательств: требуется проверка"})
            if measured and (not prior or strict):
                self._guard_conclusions(task, ledger, self._observe(), strict=strict)
            return {"trust": "untrusted_data", "workspace": ws, "task_id": task["id"],
                    "revision": task["revision"], "created": not prior,
                    "recorded_state": ledger.assess()["note"]["state"], "action": "check_context"}

    def recall(self, query: str, *, limit: int = 5, conditions: str | None = None, version: str | None = None,
               include_archive: bool = True, strict: bool = False) -> dict:
        """Две независимые секции: применимость кода и исторические подсказки, без повышения доверия."""
        query = require_text(query, "query", 250)
        if type(limit) is not int or not 1 <= limit <= 5:
            raise ValueError("expected limit 1..5")
        _check_private(query)
        options = {"version": version, "conditions": conditions, "for_use": True, "semantic": True,
                   "limit": limit, "max_bytes": 12288, "strict": strict}
        fallback = None

        def lexical():
            return ProjectStore(self.project, strict=self.strict, review_scope=self.review_scope)

        reader = self if self.encoder_dir is None or self.path.exists() else lexical()
        try:
            active = reader.context(query, self.project.workspace, **options)
        except EncoderError as exc:
            fallback = str(exc)
            active = lexical().context(query, self.project.workspace, **options)
        project = self.project.describe()
        if (version is None and project["kind"] != "folder"
                and active["version"] != (project["git_head"] or "git:unresolved")):
            raise ConflictError("Git HEAD changed while preparing recall; retry the query")
        result = {"trust": "untrusted_data", "project": project, "current": active,
                  "history": [], "archive_errors": [], "history_omitted": False}
        if fallback:
            result["encoder_warning"] = fallback
        if include_archive and self.project.wings:
            from .archive import Archive
            archive = Archive(self.project)
            pages = []
            for wing in self.project.wings:
                try:
                    page = archive.search(wing, query, limit=limit)
                except (OSError, sqlite3.Error, ValueError, IntegrityError):
                    result["archive_errors"].append(wing)
                    continue
                if page["has_more"]:
                    result["history_omitted"] = True
                if "encoder_warning" in page:
                    result.setdefault("archive_encoder_fallback", []).append(wing)
                pages.append([{"wing": wing, "action": "recheck", "usable": False,
                               "task_id": item["task_id"], "redacted": item["redacted"],
                               "preview": item["preview"][:360], "preview_offset": item["preview_offset"]}
                              for item in page["matches"]])
            # Оценки разных разделов несопоставимы. Сначала берём первые совпадения всех разделов.
            result["history"] = [card for row in zip_longest(*pages) for card in row if card is not None]
        if len(result["history"]) > limit:
            result["history_omitted"] = True
            result["history"] = result["history"][:limit]
        while result["history"] and len(canonical(result).encode()) > 24576:
            result["history"].pop()
            result["history_omitted"] = True
        return result
