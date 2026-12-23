"""Чтение закрытой копии MemPalace без HNSW, моделей, плагинов и пользовательских настроек."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from hashlib import file_digest
from itertools import groupby
from pathlib import Path

from .ledger import canonical, unique_fields

DEFAULT_COLLECTION = "mempalace_drawers"
SQLITE_SUFFIXES = (".sqlite", ".sqlite3", ".db")
MAX_BYTES = 64 * 1024 * 1024
MAX_ROWS = 100_000
_FIELDS = ("wing", "room", "source_file", "filed_at", "content_date", "line_start",
           "line_end", "chunk_index", "parent_drawer_id", "chunks", "chunk_ids")


def _chroma(conn, collection, wing):
    keys = (*_FIELDS, "chroma:document")
    slots = ",".join("?" for _ in keys)
    rows = conn.execute(f"""
        SELECT e.id, e.embedding_id, m.key, COALESCE(m.string_value, m.int_value)
        FROM embeddings e JOIN segments s ON s.id=e.segment_id AND s.scope='METADATA'
        JOIN embedding_metadata w ON w.id=e.id AND w.key='wing' AND w.string_value=?
        JOIN embedding_metadata m ON m.id=e.id AND m.key IN ({slots})
        WHERE s.collection=? ORDER BY e.id
    """, (wing, *keys, collection))
    for (_, drawer_id), group in groupby(rows, key=lambda row: row[:2]):
        meta = {key: value for _, _, key, value in group}
        yield drawer_id, meta.pop("chroma:document", None), meta


def _exact(conn, collection, wing):
    rows = conn.execute("""
        SELECT id, document, metadata_json FROM documents
        WHERE collection_id=? AND json_extract(metadata_json,'$.wing')=? ORDER BY id
    """, (collection, wing))
    for drawer_id, doc, raw in rows:
        meta = json.loads(raw, object_pairs_hook=unique_fields)
        yield drawer_id, doc, {key: meta[key] for key in _FIELDS if key in meta}


def _records(conn, collection_name, wing):
    ids = conn.execute("SELECT id FROM collections WHERE name=?", (collection_name,)).fetchall()
    if len(ids) != 1:
        raise ValueError("коллекция не найдена или имя неоднозначно")
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if {"embeddings", "embedding_metadata", "segments"} <= tables:
        backend, read = "chroma", _chroma
    elif "documents" in tables:
        backend, read = "sqlite_exact", _exact
    else:
        raise ValueError("неизвестный формат снимка MemPalace")
    groups = defaultdict(list)
    size = 0
    count = 0
    for key, content, meta in read(conn, ids[0][0], wing):
        count += 1
        if not isinstance(content, str) or not isinstance(key, str) or meta.get("wing") != wing:
            raise ValueError("нет полного текста, ID или точного wing в хранилище")
        size += len(content.encode()) + len(canonical(meta).encode()) + len(key.encode())
        if size > MAX_BYTES or count > MAX_ROWS:
            raise ValueError("слишком большой wing для одного снимка")
        parent = meta.pop("parent_drawer_id", None)
        if parent is not None and (not isinstance(parent, str) or not parent):
            raise ValueError("неверный ID группы фрагментов")
        index = meta.pop("chunk_index", None) if parent else None
        if parent and (type(index) is not int or index < 0):
            raise ValueError("неверный номер фрагмента")
        groups[parent or key].append((index, key, content, meta))
    if not groups:
        raise ValueError("нет записей для указанного wing")
    return backend, count, groups


def _combine(key, parts):
    """Фрагменты с parent_drawer_id объединяются; группы с пропусками не додумываем."""
    meta = parts[0][3]
    record = {"drawer_id": key, "wing": meta["wing"], "room": meta.get("room"), "metadata": meta}
    if any(p[0] is None for p in parts):
        if len(parts) != 1:
            raise ValueError("один ID одновременно у заметки и группы фрагментов")
    else:
        parts.sort(key=lambda p: p[0])
        ids = [p[1] for p in parts]
        for i, (index, _, text, info) in enumerate(parts):
            if index != i or not text:
                raise ValueError("пропуск, повтор номера или пустой фрагмент")
            # Даже непрерывная нумерация не гарантирует, что последняя часть на месте.
            # Размер и состав группы могут быть указаны только на одной из частей.
            count = info.pop("chunks", len(parts))
            if type(count) is not int or count != len(parts):
                raise ValueError("заявленное число фрагментов не совпадает с фактическим")
            if "chunk_ids" in info and info.pop("chunk_ids") != ids:
                raise ValueError("заявленный состав или порядок фрагментов не совпадает с фактическим")
        if any(info != meta for _, _, _, info in parts):
            raise ValueError("несовместимые метаданные фрагментов")
        record.update(chunks=len(parts), chunk_ids=ids)
    record["content"] = "".join(p[2] for p in parts)
    return record


def has_journal(path: Path) -> bool:
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = Path(str(path) + suffix)
        if sidecar.exists() or sidecar.is_symlink():
            return True
    return False


def source_file(path: Path) -> Path:
    path = path.expanduser()
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("нужен отдельный обычный файл снимка без ссылок")
    path = path.resolve()
    if path.suffix.lower() in SQLITE_SUFFIXES and has_journal(path):
        raise ValueError("нужна закрытая согласованная копия без WAL и журнала")
    return path


def fingerprint(path: Path) -> str:
    with source_file(path).open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def read_snapshot(snapshot: Path, wing: str, collection: str) -> tuple[dict, list[dict]]:
    snapshot = source_file(snapshot)
    if snapshot.suffix.lower() not in SQLITE_SUFFIXES:
        raise ValueError("ожидалась закрытая копия MemPalace .sqlite3, .sqlite или .db")
    with snapshot.open("rb") as f:
        header = f.read(20)
    if header[:16] != b"SQLite format 3\0" or header[18:20] not in (b"\x01\x01", b"\x02\x02"):
        raise ValueError("неизвестный формат файла SQLite")
    before = fingerprint(snapshot)
    # Обычный mode=ro для WAL может создать -shm/-wal. Поэтому читаем WAL-снимок
    # как неизменяемый, а у rollback journal сохраняем проверку блокировки SQLite.
    uri = snapshot.as_uri() + "?mode=ro" + ("&immutable=1" if header[18] == 2 else "")
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=0)) as conn:
            conn.execute("PRAGMA trusted_schema = OFF")
            conn.execute("PRAGMA query_only = ON")
            conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_BYTES)
            backend, physical, groups = _records(conn, collection, wing)
    except sqlite3.Error as exc:
        if (getattr(exc, "sqlite_errorcode", 0) & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise ValueError("файл SQLite занят, укажите закрытую копию") from exc
        raise ValueError("не удалось прочитать формат MemPalace Chroma или sqlite_exact") from exc
    except RecursionError as exc:
        raise ValueError("слишком глубокая вложенность метаданных снимка") from exc
    # До _combine: он проверяет и удаляет исходные декларации при сборке.
    groups_without_manifest = sum(
        1 for parts in groups.values()
        if parts[0][0] is not None
        and not any("chunks" in meta or "chunk_ids" in meta for _, _, _, meta in parts)
    )
    records = [_combine(key, groups[key]) for key in sorted(groups)]
    if collection != DEFAULT_COLLECTION:
        for record in records:
            record["collection"] = collection
    if fingerprint(snapshot) != before:
        raise ValueError("исходный файл изменился во время выгрузки")
    return {"backend": backend, "collection": collection, "wing": wing, "physical_rows": physical,
            "drawers": len(groups), "groups_without_manifest": groups_without_manifest,
            "input_sha256": before}, records
