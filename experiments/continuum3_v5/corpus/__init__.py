"""Воспроизводимые хеши и проверка обезличенного реестра VI."""

import hashlib
import json
from pathlib import Path
import re


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest_rows(rows) -> str:
    payload = json.dumps(sorted(rows), ensure_ascii=False, separators=(",", ":"))
    return sha256(payload.encode("utf-8"))


def tree_hash(root: Path) -> str:
    """Все обычные файлы в дереве, POSIX-пути; не следовать ссылкам."""
    if not root.is_dir() or root.is_symlink() or getattr(root, "is_junction", lambda: False)():
        raise ValueError(f"unavailable tree: {root}")
    rows = []
    for path in root.rglob("*"):
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError("unexpected link")
        if path.is_file():
            rows.append((path.relative_to(root).as_posix(), sha256(path.read_bytes())))
    return digest_rows(rows)


def check_registry(index: list[dict]) -> None:
    families = {}
    seen = set()
    for row in index:
        if set(row) != {"family", "case", "split", "task_sha256", "judge_sha256"}:
            raise ValueError("unexpected registry schema")
        if not re.fullmatch("vf-[0-9]+", row["family"]) or not re.fullmatch("vi-[0-9]+", row["case"]):
            raise ValueError("invalid identifiers")
        if row["split"] not in {"dev", "check", "final"}:
            raise ValueError("unknown split")
        if not all(re.fullmatch("[a-f0-9]{64}", row[k]) for k in ("task_sha256", "judge_sha256")):
            raise ValueError("invalid hash")
        if row["case"] in seen or families.setdefault(row["family"], row["split"]) != row["split"]:
            raise ValueError("repeated case or split family")
        seen.add(row["case"])
