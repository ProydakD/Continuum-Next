"""Область действия пересмотра не ограничивает видимость событий журнала."""
from __future__ import annotations

from hashlib import sha256
import re
import sqlite3
import subprocess
import sys

from .ledger import DIGEST, canonical, require_text
from .projects import Project, _identity, _line


class Connection(sqlite3.Connection):
    # Один снимок Git и одна проекция на транзакцию, в том числе у параллельных читателей.
    binding: dict | None = None
    planning = False


def _reflog_birth(stream) -> str | None:
    # Linux stat() в Python не даёт времени создания, а inode переиспользуется.
    # Читаем метаданные того же дескриптора, без PATH, имени файла и локали.
    if sys.platform != "linux":
        return None
    try:
        value = subprocess.check_output(
            ["/usr/bin/stat", "--format=%.9W", "-"], stdin=stream, stderr=subprocess.DEVNULL,
            env={"LC_ALL": "C"}, timeout=2).strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return value.decode("ascii") if re.fullmatch(rb"[1-9][0-9]*\.[0-9]{9}", value) else None


def branch_identity(project: Project, head: str | None) -> dict | None:
    loc = project.location
    if not (head and loc.private and loc.common):
        return None
    ref = _line(loc.private / "HEAD")
    if not ref.startswith("ref: refs/heads/"):
        return None
    log = loc.common / "logs" / ref[5:]
    if not log.is_file() or log.resolve() != log:
        return None
    # Не сохраняем автора и сообщение. Пересоздание ref даже на том же SHA
    # обычно заменяет файл журнала; требуем также запись основания ветки.
    with log.open("rb") as stream:
        first = stream.readline(8192)
        birth = _reflog_birth(stream)
    if not first.startswith(b"0" * len(head) + b" ") or not first.endswith(b"\n"):
        return None
    epoch = sha256(_identity("reflog", log).encode() + first).hexdigest()
    branch = {"kind": "branch", "name": ref[16:], "commit": head, "epoch": epoch}
    if birth:
        branch["birth"] = birth
    return branch


def resolve(project: Project | None, requested: str | None) -> dict | None:
    git = project and project.location.kind != "folder"
    if requested is None and not git:
        return None
    requested = "checkout" if requested is None else require_text(requested, "review_scope", 500)
    origin = {}
    if project:
        origin.update(project_id=project.identity, checkout_id=project.location.checkout)
    if git:
        origin["head"] = project.revision
        origin["branch"] = branch_identity(project, origin["head"])
    if requested == "checkout" and git:
        target = {"kind": "checkout", "checkout_id": origin["checkout_id"]}
    elif requested == "project":
        target = {"kind": "project"}
    elif requested.startswith("branch:") and git:
        target = origin["branch"]
        if not target or target["name"] != requested[7:]:
            raise ValueError("review requires the named current branch, a resolved commit and its creation reflog")
    elif requested.startswith("release:"):
        name, sep, digest = requested[8:].rpartition(":")
        if not sep or not DIGEST.fullmatch(digest):
            raise ValueError("expected release:ID:SHA256")
        target = {"kind": "release", "id": require_text(name, "release", 128), "sha256": digest}
    else:
        raise ValueError("expected project, release:ID:SHA256 or Git checkout / branch:NAME")
    return {"target": target, "origin": origin}


def same_target(scope: dict, current: dict | None) -> bool:
    if scope == current:
        return True
    if not current or scope["kind"] != "branch" or current["kind"] != "branch":
        return False
    # Не теряем пересмотры старых журналов при обновлении. Если точная
    # идентичность уже была записана, молча отбрасывать её тоже нельзя.
    if "birth" not in scope:
        return scope == {key: value for key, value in current.items() if key != "birth"}
    if "birth" not in current and current == {key: value for key, value in scope.items() if key != "birth"}:
        raise ValueError("cannot verify branch reflog birth time")
    return False


def applies(conn: Connection, scope: dict | None) -> bool:
    if not scope or scope["kind"] == "project":
        return True
    binding = conn.binding
    if not binding:
        return False
    if conn.planning:
        return same_target(scope, binding["target"])
    origin = binding["origin"]
    return (same_target(scope, binding["target"]) or same_target(scope, origin.get("branch"))
            or (scope["kind"] == "checkout" and scope["checkout_id"] == origin.get("checkout_id")))


def fingerprint(binding: dict | None) -> str | None:
    return sha256(canonical(binding).encode()).hexdigest() if binding else None
