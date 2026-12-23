"""Импорт одного wing из полного снимка. Заметки не являются свидетельствами."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from enum import Enum
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from .ledger import Ledger, canonical, require_text, unique_fields
from .mempalace_snapshot import (
    DEFAULT_COLLECTION,
    MAX_BYTES,
    MAX_ROWS,
    SQLITE_SUFFIXES,
    fingerprint,
    has_journal,
    read_snapshot,
    source_file,
)
from .privacy import contains_secret
from .store import APPLICATION, DEFAULT_DB, SCHEMA, ConflictError, IntegrityError, Store


def add_parser(sub) -> None:
    p = sub.add_parser("import-mempalace", help="проверить снимок MemPalace; запись в отдельную БД только с --apply")
    p.add_argument("snapshot", type=Path, help="закрытая копия SQLite или полные записи JSON / JSONL, не превью")
    p.add_argument("--wing", required=True, help="точное имя одного проекта в снимке")
    p.add_argument("--collection", default=DEFAULT_COLLECTION, help="имя коллекции, по умолчанию mempalace_drawers")
    p.add_argument("--target", type=Path, help="новая БД импорта или предыдущий импорт того же wing")
    p.add_argument("--expect-sha256", help="отпечаток файла из предварительного отчёта")
    p.add_argument("--apply", action="store_true", help="запись с --target и --expect-sha256 из предпросмотра")


def execute(args: argparse.Namespace) -> dict:
    if args.apply and not args.expect_sha256:
        raise ValueError("--apply требует --expect-sha256 из предварительного отчёта")
    return import_drawers(args.snapshot, wing=args.wing, workspace=args.workspace, target=args.target,
                          working_db=args.db, apply=args.apply, expected_sha256=args.expect_sha256,
                          actor=args.actor or "mempalace-import", collection=args.collection)


def _decode(raw: str):
    def invalid_number(_):
        raise ValueError("nonfinite number")

    return json.loads(raw, object_pairs_hook=unique_fields, parse_constant=invalid_number)


class _LineError(Enum):
    UTF8 = "invalid_utf8"
    JSON = "invalid_json"


def _records(raw: bytes, suffix: str):
    if suffix == ".json":
        try:
            records = _decode(raw.decode("utf-8-sig"))
        except (ValueError, RecursionError):
            raise ValueError("некорректный JSON снимка") from None
        yield from enumerate(records if isinstance(records, list) else [records], 1)
    else:
        for i, line in enumerate(BytesIO(raw), 1):
            if line.strip():
                try:
                    yield i, _decode(line.decode("utf-8-sig"))
                except UnicodeDecodeError:
                    yield i, _LineError.UTF8
                except (ValueError, RecursionError):
                    yield i, _LineError.JSON


def _text(value, label: str, limit: int = 500) -> str:
    """ID и метаданные не нормализуем: другой регистр или пробелы могут менять принадлежность."""
    if require_text(value, label, limit) != value or any(c in value for c in "\n\r\t"):
        raise ValueError(f"invalid_{label}")
    if contains_secret(value):
        raise ValueError("sensitive_data")
    value.encode("utf-8")
    return value


def _note(record: dict, wing: str, collection: str) -> tuple[dict, str] | None:
    if not isinstance(record, dict) or not isinstance(record.get("metadata", {}), dict):
        raise ValueError("invalid_record")
    meta = record.get("metadata", {})

    def field(*names, metadata=True):
        values = [obj[name] for obj in ((record, meta) if metadata else (record,))
                  for name in names if obj.get(name) not in (None, "")]
        if not values:
            return None
        if any(type(value) is not type(values[0]) or value != values[0] for value in values[1:]):
            raise ValueError("conflicting_" + names[0])
        return values[0]

    if _text(field("wing"), "wing", 128) != wing:
        return None
    if record.get("rejected") in ("sensitive_data", "invalid_record"):
        raise ValueError(record["rejected"])
    if any(obj.get("collection", collection) != collection for obj in (record, meta)):
        raise ValueError("conflicting_collection")
    key = _text(field("drawer_id", "id", metadata=False), "drawer_id")
    content = field("content", "text", metadata=False)
    require_text(content, "content", 100_000)
    if contains_secret(content):
        raise ValueError("sensitive_data")
    origin = {"kind": "mempalace", "id": key, "wing": wing, "collection": collection,
              "sha256": sha256(content.encode()).hexdigest()}
    for name, value, limit in (("room", field("room"), 250), ("source", field("source_file", "source"), 4096),
                               ("date", field("filed_at", "date"), 128), ("content_date", field("content_date"), 128)):
        if value is not None:
            origin[name] = _text(value, name, limit)
    for name in ("date", "content_date"):
        if name in origin:
            try:
                datetime.fromisoformat(origin[name])
            except ValueError:
                raise ValueError("invalid_date") from None
    for name in ("line_start", "line_end", "chunk_index"):
        value = field(name)
        if value is not None:
            if type(value) is not int or value < 0:
                raise ValueError("invalid_" + name)
            origin[name] = value
    if "line_end" in origin and origin["line_end"] < origin.get("line_start", 0):
        raise ValueError("invalid_line_range")
    ids = field("chunk_ids")
    count = field("chunks")
    parent = field("parent_drawer_id")
    if count is not None and (type(count) is not int or count < 1):
        raise ValueError("invalid_chunk_count")
    # Без chunks это может быть номер самостоятельной заметки в исходном файле.
    if count is not None and origin.get("chunk_index", 0) >= count:
        raise ValueError("invalid_chunk_index")
    if ids is not None:
        if not isinstance(ids, list) or not ids or len(ids) > 512:
            raise ValueError("invalid_chunk_ids")
        origin["chunk_ids"] = [_text(k, "chunk_id") for k in ids]
        if len(set(ids)) != len(ids) or count not in (None, len(ids)):
            raise ValueError("invalid_chunk_count")
        # mempalace_get_drawer вкладывает метаданные первого фрагмента в логическую запись.
        if parent not in (None, key) or origin.pop("chunk_index", 0) != 0:
            raise ValueError("invalid_chunk_group")
    elif parent is not None or count not in (None, 1):
        raise ValueError("incomplete_drawer")
    if len(canonical(origin).encode()) > 16384:
        raise ValueError("oversized_metadata")
    if any(not s.strip() for s in _chunks(content)):
        raise ValueError("empty_fragment")
    return origin, content


def _chunks(content: str):
    start = 0
    while len(content) - start > 1500:
        # По возможности сохраняем слова целиком, не оставляем отдельный фрагмент из одного \n.
        end = start + 1500 if len(content) - start >= 1800 else (start + len(content)) // 2
        boundary = max(content.rfind(c, end - 180, end) for c in " \n\t") + 1 or end
        yield content[start:boundary]
        start = boundary
    yield content[start:]


def _plan(records, wing: str, collection: str, known: dict) -> tuple[list, list]:
    rows, pending = [], []
    groups = defaultdict(list)
    by_hash = {origin["sha256"]: key for key, (origin, _) in known.items()}
    for number, record in records:
        if len(rows) == MAX_ROWS:
            raise ValueError("слишком много строк снимка")
        row = {"row": number}
        rows.append(row)
        if isinstance(record, _LineError):
            row.update(status="rejected", reason="invalid_record", detail=record.value)
            continue
        try:
            note = _note(record, wing, collection)
        except (ValueError, RecursionError) as exc:
            reason = "invalid_record" if isinstance(exc, (UnicodeError, RecursionError)) else str(exc)
            row.update(status="rejected", reason=reason)
            continue
        if note is None:
            row.update(status="skipped", reason="other_wing")
            continue
        origin, content = note
        row.update(origin=origin, missing=[k for k in ("room", "source", "date") if k not in origin])
        groups[origin["id"]].append((row, content))

    for key, group in groups.items():
        first, content = group[0]
        if key in known:
            previous, task_id = known[key]
            for row, _ in group:
                row["task_id"] = task_id
                if row["origin"] == previous:
                    row.update(status="skipped", reason="already_imported")
                else:
                    row.update(status="rejected", reason="id_conflict")
        elif any(row["origin"] != first["origin"] for row, _ in group):
            # Порядок в файле не должен определять, какой из несовместимых вариантов принят.
            for row, _ in group:
                row.update(status="rejected", reason="id_conflict")
        else:
            first["status"] = "planned"
            pending.append((first, content))
            other = by_hash.setdefault(first["origin"]["sha256"], key)
            if other != key:
                first["same_content_as"] = other
            for row, _ in group[1:]:
                row.update(status="skipped", reason="duplicate", duplicate_of=first["row"])
    return rows, pending


def _key(wing: str, drawer_id: str) -> str:
    return "mempalace:" + sha256(canonical([wing, drawer_id]).encode()).hexdigest()


def _registered(conn: sqlite3.Connection, workspace: str, wing: str) -> dict:
    """Маркер назначения — события самого импорта. Обычная или смешанная БД недопустима."""
    if (conn.execute("PRAGMA application_id").fetchone()[0] != APPLICATION or
            conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA):
        raise IntegrityError("ожидалась отдельная БД импорта Continuum")
    found = {}
    for row in conn.execute("SELECT * FROM events WHERE revision=1"):
        event = Store._decode(row)
        origin = event["payload"].get("origin") if isinstance(event["payload"], dict) else None
        if (event["action"] != "created" or event["workspace"] != workspace or
                not isinstance(origin, dict) or origin.get("kind") != "mempalace" or
                origin.get("wing") != wing or not isinstance(origin.get("id"), str) or
                event["request_key"] != _key(wing, origin["id"])):
            raise IntegrityError("назначение не является отдельным импортом этого wing и workspace")
        found[origin["id"]] = (origin, event["task_id"])
    if not found:
        raise IntegrityError("назначение уже существует, но не содержит импорт MemPalace")
    total, completed = conn.execute("""
        SELECT COUNT(*), SUM(action='completed') FROM events
        WHERE seq IN (SELECT MAX(seq) FROM events GROUP BY workspace, task_id)
    """).fetchone()
    if total != len(found) or completed != total:
        raise IntegrityError("в архиве есть изменённые или незакрытые задачи")
    return found


def _target(path: Path | None, working_db: Path, snapshot: Path, workspace: str, wing: str) -> tuple[Path | None, dict]:
    if path is None:
        return None, {}
    path = path.expanduser()
    if path.is_symlink() or path.suffix.lower() not in SQLITE_SUFFIXES:
        raise ValueError("--target должен быть отдельным обычным файлом .sqlite3, .sqlite или .db")
    path = path.resolve()
    if path in (snapshot, working_db.expanduser().resolve(), DEFAULT_DB.resolve()):
        raise ValueError("--target не должен совпадать со снимком или рабочей БД")
    if has_journal(path):
        raise IntegrityError("закройте БД назначения перед импортом")
    if not path.exists():
        return path, {}
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("ожидался отдельный файл БД без жёстких ссылок")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA trusted_schema = OFF")
        return path, _registered(conn, workspace, wing)


def _batches(content: str):
    batch, size = [], 2
    for i, fragment in enumerate(_chunks(content), 1):
        claim = {"kind": "claim", "id": f"note.{i}", "text": fragment}
        cost = len(canonical(claim).encode()) + 1
        if size + cost > 16384 or len(batch) == 64:
            yield batch
            batch, size = [], 2
        batch.append(claim)
        size += cost
    yield batch


def _check_archive(store: Store, conn: sqlite3.Connection, workspace: str, task_id: str, origin: dict) -> None:
    saved, archived = store._read(conn, task_id, workspace)
    content = "".join(c["text"] for c in archived.claims.values())
    if (saved["origin"] != origin or saved["status"] != "done" or saved["conclusions"]
            or archived.evidence or archived.withdrawn or archived.experiments or archived.attempts
            or sha256(content.encode()).hexdigest() != origin.get("sha256")):
        raise IntegrityError("импортированная заметка не прошла сверку")


def _save(store: Store, conn: sqlite3.Connection, workspace: str, origin: dict, content: str) -> str:
    """Один drawer = одна архивная задача. Обычные события, но без поддержки и принятых выводов."""
    title = f"MemPalace · {origin.get('room', 'без темы')} · {origin['id']}"
    next_step = "Перепроверить первоисточник перед использованием"
    body = {"title": title[:250].strip(), "objective": next_step, "next_step": next_step, "origin": origin}
    ledger = Ledger()
    task = store._append(conn, {}, ledger, workspace, "created", body, _key(origin["wing"], origin["id"]))
    store._append(conn, task, ledger, workspace, "claimed", {"seconds": 7200})
    batches = list(_batches(content))
    for batch in batches[:-1]:
        store._append(conn, task, ledger, workspace, "checkpointed",
                      {"entries": batch, "release": False, "result": "Фрагменты заметки", "next_step": next_step})
    store._append(conn, task, ledger, workspace, "completed",
                  {"entries": batches[-1], "result": "Непроверенная заметка MemPalace", "conclusions": []})
    _check_archive(store, conn, workspace, task["id"], origin)
    return task["id"]


def _check_file(snapshot: Path, expected: str) -> None:
    if fingerprint(snapshot) != expected:
        raise IntegrityError("снимок MemPalace изменился во время проверки")


def import_drawers(snapshot: Path, *, wing: str, workspace: str, target: Path | None = None,
                   working_db: Path = DEFAULT_DB, actor: str = "mempalace-import",
                   apply: bool = False, expected_sha256: str | None = None,
                   collection: str = DEFAULT_COLLECTION) -> dict:
    """Проверить один проект и, только при apply=True, записать его в отдельный архив."""
    if type(apply) is not bool or (apply and not target):
        raise ValueError("--apply требует --target")
    wing = _text(wing, "wing", 128)
    workspace = _text(workspace, "workspace", 128)
    collection = _text(collection, "collection", 250)
    snapshot = source_file(snapshot)
    suffix = snapshot.suffix.lower()
    if suffix in SQLITE_SUFFIXES:
        info, drawers = read_snapshot(snapshot, wing, collection)
        digest = info["input_sha256"]
        records = enumerate(drawers, 1)
    elif suffix in (".json", ".jsonl", ".ndjson"):
        with snapshot.open("rb") as src:
            raw = src.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("снимок превышает 64 МиБ: разделите на несколько файлов")
        digest = sha256(raw).hexdigest()
        info = {"backend": suffix[1:], "collection": collection}
        records = _records(raw, suffix)
    else:
        raise ValueError("укажите закрытую копию SQLite, файл .json или .jsonl")
    if expected_sha256 is not None and digest != expected_sha256:
        raise IntegrityError("SHA-256 снимка не совпадает с предварительным отчётом")
    target, known = _target(target, working_db, snapshot, workspace, wing)
    if any(origin.get("collection") != collection for origin, _ in known.values()):
        raise IntegrityError("в архиве используется другая коллекция")
    rows, pending = _plan(records, wing, collection, known)
    report = {"schema": "continuum.mempalace/1", "trust": "untrusted_data", "mode": "apply" if apply else "preview",
              "workspace": workspace, "wing": wing, "sha256": digest, "target": str(target) if target else None,
              "source": info, "total": len(rows), "rows": rows,
              "rooms": dict(Counter(r["origin"]["room"] for r in rows if "room" in r.get("origin", {}))),
              "missing": dict(Counter(k for r in rows for k in r.get("missing", [])))}

    def write(path: Path):
        store = Store(path, actor=actor, scope=workspace)
        with store._tx(write=True) as conn:
            if known and _registered(conn, workspace, wing) != known:
                raise ConflictError("состав БД назначения изменился; повторите предварительный отчёт")
            if known and conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise IntegrityError("ошибка проверки БД назначения")
            for origin, task_id in known.values():
                _check_archive(store, conn, workspace, task_id, origin)
            for row, content in pending:
                task_id = _save(store, conn, workspace, row["origin"], content)
                row.update(status="imported", task_id=task_id)
            _check_file(snapshot, digest)
        report["audit"] = store.audit(workspace)

    if apply and target and known:
        write(target)
    elif apply and target and pending:
        # Публикуем новый файл лишь после атомарной записи и полного аудита, не перезаписывая соседний.
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=target.parent) as tmp:
            staging = Path(tmp) / "transfer.sqlite3"
            write(staging)
            if Path(str(staging) + "-wal").exists():
                raise IntegrityError("незавершённый WAL временной БД")
            _check_file(snapshot, digest)
            staging.chmod(0o600)
            os.link(staging, target)
    else:
        _check_file(snapshot, digest)
    counts = Counter(r["status"] for r in rows)
    report.update({status: counts[status] for status in ("planned", "imported", "skipped", "rejected")})
    return report
