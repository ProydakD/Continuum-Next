"""Короткие заметки и поиск по текущему проекту поверх того же журнала задач."""
from __future__ import annotations

from contextlib import contextmanager
from copy import copy
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path
import re
import sqlite3

from .applicability import flag
from .context import PAGE_OVERHEAD, check_evidence_mode
from .ledger import CORRECTION_PREFIX, REPLACEMENT_PREFIX, Ledger, canonical, identifier, require_text
from .privacy import contains_secret
from .projects import Project
from .store import ConflictError, IntegrityError, Store

_COMMIT = re.compile(r"[a-fA-F0-9]{40}(?:[a-fA-F0-9]{24})?")
_FALLBACK_PAGE = "lex:"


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


def _withdrawal_reason(task_id: str, expected_revision: int, reason: str) -> str:
    identifier(task_id)
    if type(expected_revision) is not int or not 1 <= expected_revision <= 2**63 - 1:
        raise ValueError("expected_revision must be a positive revision")
    reason = require_text(reason, "reason", 500)
    _check_private(reason)
    return reason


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
                    related=None, complete_basis=False, required_conclusions=None, allow_unverified=False):
        if isinstance(request_key, str) and request_key.strip().startswith("memory:"):
            raise ValueError("reserved project memory key")
        if version is None:
            version = self.project.revision
        return super().create_task(title, objective, next_step, workspace, request_key,
                                   version=version, related=related, complete_basis=complete_basis,
                                   required_conclusions=required_conclusions, allow_unverified=allow_unverified)

    def context(self, query=None, workspace="lab", **kwargs):
        implicit_head = ((kwargs.get("for_use") or kwargs.get("require_origin"))
                         and kwargs.get("version") is None and self.project.location.kind != "folder")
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

    def _note_input(self, title, text, observation, source, conditions, version, sha256_hex,
                    project_version, complete_basis):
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
        _check_private([title, entries])
        return task_input, entries, commit_spelling

    def _save_note(self, db, task_input, entries, commit_spelling, *, replacement=False):
        measured = len(entries) == 2
        if measured and "version" not in task_input and (revision := self.project.revision):
            task_input = {**task_input, "version": revision}
        key = _note_key(task_input, entries)
        ws = self.project.workspace
        row = db.execute("SELECT task_id FROM events WHERE workspace=? AND request_key=?", (ws, key)).fetchone()
        prior = row[0] if row else None
        if commit_spelling is not None and (not prior or commit_spelling != entries[1]["version"]):
            prior = self._legacy_note(db, task_input, entries, commit_spelling.strip()) or prior
        if prior:
            if replacement:
                task, ledger = self._original_note(db, prior)
                packet = ledger.packet(task)
                self._restrict_context(db, packet, [])
                if any(obs.get("binding_conflict") for obs in packet["evidence"]):
                    raise ConflictError("replacement note has a conflicting Git version")
            else:
                task, ledger = self._read(db, prior, ws)
                if "note" not in ledger.claims:
                    raise ConflictError("reserved project memory key is already in use")
            # Повтор никогда не возрождает отозванное или устаревшее заключение.
            return task, ledger, False

        ledger = Ledger()
        task = self._append(db, {}, ledger, ws, "created", task_input, key)
        self._append(db, task, ledger, ws, "claimed", {"seconds": 600})
        self._append(db, task, ledger, ws, "completed", {
            "entries": entries, "conclusions": ["note"] if measured else [],
            "result": "Записано наблюдение" if measured else "Без доказательств: требуется проверка"})
        return task, ledger, True

    def remember(self, title: str, text: str, *, observation: str | None = None, source: str | None = None,
                 conditions: str | None = None, version: str | None = None, sha256_hex: str | None = None,
                 project_version: str | None = None, strict: bool = False, complete_basis: bool = False) -> dict:
        strict = flag(strict) or self.strict
        note = self._note_input(title, text, observation, source, conditions, version, sha256_hex,
                                project_version, complete_basis)
        with self._tx(write=True) as db:
            task, ledger, created = self._save_note(db, *note)
            if observation is not None and (created or strict):
                self._guard_conclusions(task, ledger, self._observe(), strict=strict)
            return {"trust": "untrusted_data", "workspace": self.project.workspace, "task_id": task["id"],
                    "revision": task["revision"], "created": created,
                    "recorded_state": ledger.assess()["note"]["state"], "action": "check_context"}

    def _original_note(self, db, task_id):
        """Разрешаем автоматические сверки, но не закрываем заново задачу, которую уже вели вручную."""
        initial = []

        def inspect(event):
            if event["revision"] <= 3:
                initial.append(event)
            elif event["action"] != "source_reviewed":
                raise ConflictError("note was edited or reopened; review its history")

        task, ledger = self._read(db, task_id, self.project.workspace, emit=inspect)
        if [row["action"] for row in initial] != ["created", "claimed", "completed"]:
            raise ConflictError("expected a completed remember note")
        first, _, last = initial
        entries = last["payload"]["entries"]
        if (first["request_key"] != _note_key(first["payload"], entries)
                or set(ledger.claims) != {"note"} or set(ledger.evidence) - {"basis"}
                or ledger.withdrawn or ledger.experiments or ledger.attempts or ledger.streams
                or "delivery" in task or task.get("related")):
            raise ConflictError("expected an original remember note")
        return task, ledger

    def _withdraw_original(self, db, task, ledger, reason, request_key, *, correction=None):
        ws = self.project.workspace
        step = "Отозвать заметку"
        link = None
        completion = {"entries": [{"kind": "withdraw", "target": key, "reason": reason}
                                  for key in ["note", *ledger.evidence]],
                      "conclusions": [], "result": "Заметка отозвана"}
        if correction:
            step = "Исправить заметку"
            link = REPLACEMENT_PREFIX + correction["task_id"] + ":" + task["id"]
            completion.update(result="Исправлено в заметке " + correction["task_id"], correction=correction)
        self._append(db, task, ledger, ws, "reopened", {"reason": reason, "next_step": step}, link)
        self._append(db, task, ledger, ws, "claimed", {"seconds": 600})
        self._append(db, task, ledger, ws, "completed", completion, request_key)

    def withdraw_note(self, task_id: str, *, expected_revision: int, reason: str) -> dict:
        """Отозвать исходную заметку и её основание во всех рабочих копиях проекта."""
        reason = _withdrawal_reason(task_id, expected_revision, reason)
        request = canonical([task_id, expected_revision, reason])
        request_key = "memory:withdraw:" + sha256(request.encode()).hexdigest()
        ws = self.project.workspace
        with self._tx(write=True) as db:
            prior = db.execute("SELECT task_id, action, revision FROM events WHERE workspace=? AND request_key=?",
                               (ws, request_key)).fetchone()
            if prior:
                if prior["task_id"] != task_id or prior["action"] != "completed":
                    raise ConflictError("reserved withdrawal key is already in use")
                task, ledger = self._read(db, task_id, ws, prior["revision"])
                if ledger.withdrawn.get("note", {}).get("reason") != reason:
                    raise IntegrityError("withdrawal does not match the recorded reason")
            else:
                task, ledger = self._original_note(db, task_id)
                self._check_revision(task, expected_revision)
                self._withdraw_original(db, task, ledger, reason, request_key)
            return {"trust": "untrusted_data", "workspace": ws, "task_id": task_id, "revision": task["revision"],
                    "recorded_state": "withdrawn", "repeated": prior is not None, "action": "check_context"}

    def correct_note(self, task_id: str, *, expected_revision: int, reason: str, title: str, text: str,
                     observation: str | None = None, source: str | None = None, conditions: str | None = None,
                     version: str | None = None, sha256_hex: str | None = None, project_version: str | None = None,
                     strict: bool = False, complete_basis: bool = False) -> dict:
        """Отозвать одну ошибочную заметку и сохранить замену с собственным основанием."""
        reason = _withdrawal_reason(task_id, expected_revision, reason)
        note = self._note_input(title, text, observation, source, conditions, version, sha256_hex,
                                project_version, complete_basis)
        # Повтор распознаётся по запросу до подстановки текущего HEAD. Квитанция относится к моменту записи.
        strict = flag(strict) or self.strict
        request = canonical([task_id, expected_revision, reason, note, strict])
        request_hash = sha256(request.encode()).hexdigest()
        # У заметки одна прямая замена. У замены может быть несколько исходных заметок.
        request_key = CORRECTION_PREFIX + task_id
        ws = self.project.workspace
        with self._tx(write=True) as db:
            prior = db.execute("SELECT * FROM events WHERE workspace=? AND request_key=?", (ws, request_key)).fetchone()
            if prior:
                saved = self._decode(prior)["payload"].get("correction")
                if not saved or prior["task_id"] != task_id or prior["action"] != "completed":
                    raise ConflictError("reserved correction key is already in use")
                if saved["request_hash"] != request_hash:
                    raise ConflictError("note already corrected; review its replacement")
                old, _ = self._read(db, task_id, ws, prior["revision"])
                target, _ = self._read(db, saved["task_id"], ws, saved["revision"])
                if target["head"] != saved["head"] or target["updated_seq"] >= old["updated_seq"]:
                    raise IntegrityError("correction does not match the recorded replacement")
                return self._correction_result(old, target, created=False, repeated=True)
            old, ledger = self._original_note(db, task_id)
            self._check_revision(old, expected_revision)
            if ledger.evidence and observation is None:
                raise ValueError("correcting a measured note requires a new observation")
            target, target_ledger, created = self._save_note(db, *note, replacement=True)
            if target["id"] == task_id:
                raise ConflictError("the replacement is the original note")
            correction = {"task_id": target["id"], "revision": target["revision"], "head": target["head"],
                          "request_hash": request_hash}
            self._withdraw_original(db, old, ledger, reason, request_key, correction=correction)
            # Внешний файл может измениться и во время записи отзыва. Проверяем перед COMMIT.
            if target_ledger.evidence:
                self._guard_conclusions(target, target_ledger, self._observe(), strict=strict, conditions=conditions)
            return self._correction_result(old, target, created=created, repeated=False)

    @staticmethod
    def _correction_result(old, target, *, created, repeated):
        return {"trust": "untrusted_data", "workspace": old["workspace"], "action": "check_context",
                "corrected_task_id": old["id"], "corrected_revision": old["revision"],
                "task_id": target["id"], "revision": target["revision"], "created": created,
                "repeated": repeated}

    def _recall_history(self, query: str, limit: int, include_archive: bool) -> dict:
        result = {"history": [], "archive_errors": [], "history_omitted": False}
        if not include_archive or not self.project.wings:
            return result
        from .archive import Archive

        self.project.check()
        archive = Archive(self.project)
        pages = []
        for wing in self.project.wings:
            try:
                hits = archive.search(wing, query, limit=limit)
            except (OSError, sqlite3.Error, ValueError, IntegrityError):
                result["archive_errors"].append(wing)
                continue
            if hits["has_more"]:
                result["history_omitted"] = True
            if "encoder_warning" in hits:
                result.setdefault("archive_encoder_fallback", []).append(wing)
            pages.append([{"wing": wing, "action": "recheck", "usable": False,
                           "task_id": item["task_id"], "redacted": item["redacted"],
                           "preview": item["preview"][:360], "preview_offset": item["preview_offset"]}
                          for item in hits["matches"]])
        # Оценки разных разделов несопоставимы. Сначала берём первые совпадения всех разделов.
        result["history"] = [card for row in zip_longest(*pages) for card in row if card is not None]
        if len(result["history"]) > limit:
            result["history_omitted"] = True
            result["history"] = result["history"][:limit]
        return result

    def recall(self, query: str, *, limit: int = 5, conditions: str | None = None, version: str | None = None,
               include_archive: bool = True, strict: bool = False, require_origin: bool = False,
               require_match: bool = False, page: str | None = None, evidence_mode: str = "full",
               fit_compact: bool = False, share_sources: bool = False, explain: bool = False) -> dict:
        """Продолжение относится только к текущей памяти. Архив опрашивается на первой странице."""
        query = require_text(query, "query", 250)
        check_evidence_mode(evidence_mode, for_use=True)
        if type(limit) is not int or not 1 <= limit <= 5:
            raise ValueError("expected limit 1..5")
        _check_private(query)
        # Архив может загружать модель. Сверяем HEAD и watch уже после этой работы.
        first_page = page is None or page == "first"
        history = self._recall_history(query, limit, include_archive) if first_page else None
        warnings = []
        reader = self
        if isinstance(page, str) and page.startswith(_FALLBACK_PAGE):
            # Сбой возможен и после загрузки модели, при чтении векторов. Продолжаем
            # прежний порядок даже при восстановлении модели между страницами.
            page = page.removeprefix(_FALLBACK_PAGE)
            if page == "first":
                raise ValueError("expected next_page from a previous recall")
            reader = copy(self)
            reader.encoder_dir = None
            warnings.append("continuing the previous search without the local encoder")
        # На странице место для маркера берём из общего бюджета ответа.
        budget = 12288 + (PAGE_OVERHEAD if page is not None else 0)
        active = reader.context(query, self.project.workspace, version=version, conditions=conditions,
                                for_use=True, semantic=True, limit=limit, max_bytes=budget, page=page,
                                strict=strict, require_origin=require_origin, require_match=require_match,
                                evidence_mode=evidence_mode, fit_compact=fit_compact, share_sources=share_sources,
                                explain=explain, _encoder_warnings=warnings)
        if warnings and active.get("next_page"):
            active["next_page"] = _FALLBACK_PAGE + active["next_page"]
        project = {**self.project.describe(), "strict": strict or self.strict}
        if (version is None and project["kind"] != "folder"
                and active["version"] != (project["git_head"] or "git:unresolved")):
            raise ConflictError("Git HEAD changed while preparing recall; retry the query")
        warning = {"encoder_warning": warnings[0]} if warnings else {}
        if history is None:
            return {"trust": "untrusted_data", "current": active, **warning}
        result = {"trust": "untrusted_data", "project": project, "current": active, **history, **warning}
        while result["history"] and len(canonical(result).encode()) > 24576:
            result["history"].pop()
            result["history_omitted"] = True
        return result
