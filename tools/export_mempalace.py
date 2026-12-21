"""Один wing из закрытой копии MemPalace Chroma / sqlite_exact в JSONL.

Читаем документы и метаданные SQLite без загрузки HNSW, моделей, плагинов,
настроек пользователя или кода MemPalace. Не запускать на рабочей БД.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_next.ledger import canonical
from continuum_next.mempalace_import import _note, _text
from continuum_next.mempalace_snapshot import (
    DEFAULT_COLLECTION,
    MAX_BYTES,
    read_snapshot,
)


def export_drawers(snapshot: Path, *, wing: str, output: Path, collection: str = DEFAULT_COLLECTION) -> dict:
    wing = _text(wing, "wing", 128)
    collection = _text(collection, "collection", 250)
    output = output.expanduser()
    if output.suffix.lower() not in (".jsonl", ".ndjson"):
        raise ValueError("нужен новый файл .jsonl")
    info, records = read_snapshot(snapshot, wing, collection)
    data = bytearray()
    rejected = 0
    for record in records:
        # Не записываем в промежуточный файл секреты или некорректные данные.
        # Строка-заместитель сохраняет знаменатель в отчёте об импорте.
        try:
            _note(record, wing, collection)
        except ValueError as exc:
            reason = "sensitive_data" if str(exc) == "sensitive_data" else "invalid_record"
            record = {"wing": wing, "rejected": reason}
            rejected += 1
        data.extend((canonical(record) + "\n").encode())
        if len(data) > MAX_BYTES:
            raise ValueError("снимок JSONL превышает 64 МиБ")
    with TemporaryDirectory(dir=output.parent) as tmp:
        staging = Path(tmp) / "transfer.jsonl"
        staging.write_bytes(data)
        staging.chmod(0o600)
        os.link(staging, output)
    return {**info, "rejected": rejected, "sha256": sha256(data).hexdigest(), "output": str(output.resolve())}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="закрытая копия chroma.sqlite3 или sqlite_exact.sqlite3")
    parser.add_argument("--wing", required=True, help="точное имя проекта")
    parser.add_argument("--collection", default=DEFAULT_COLLECTION)
    parser.add_argument("--output", type=Path, required=True, help="новый приватный файл .jsonl")
    args = parser.parse_args()
    try:
        print(canonical(export_drawers(**vars(args))))
    except (OSError, sqlite3.Error, ValueError, RecursionError) as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
