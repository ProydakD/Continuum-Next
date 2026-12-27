"""Получение неизменённых файлов из публичных Git-объектов. Запуска исходников здесь нет."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

LAB = Path(__file__).resolve().parents[2]
CACHE = Path(tempfile.gettempdir()) / "cn3-field-20261227" / "sources"
# Явный список экспортируемых файлов. Не ставим пакеты и не выполняем сборку.
SOURCES = {
    "humanize": ("python-humanize/humanize", "LICENCE", "src/humanize/i18n.py",
                 "src/humanize/number.py", "src/humanize/filesize.py"),
    "pluralize": ("plurals/pluralize", "LICENSE", "pluralize.js"),
    "slugify": ("simov/slugify", "LICENSE", "slugify.js"),
    "python-markdown2": ("trentm/python-markdown2", "LICENSE.txt", "lib/markdown2.py"),
    "TinyColor": ("bgrins/TinyColor", "LICENSE", "tinycolor.js"),
}


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def url(family):
    return "https://github.com/" + SOURCES[family][0]


def manifests(split):
    if split not in ("dev", "heldout"):
        raise ValueError(split)
    paths = sorted((LAB / "corpus" / split).glob("*.json"), key=lambda p: p.name.casefold())
    if not paths:
        raise FileNotFoundError(split)
    return [json.loads(p.read_bytes()) for p in paths]


def git(family, *args):
    repo = CACHE / "repos" / family
    return subprocess.run(
        ["git", "--no-replace-objects", "-C", repo, *args],
        capture_output=True, check=True, timeout=60,
    ).stdout


def export(family, sha):
    """Проекция строго из blob Git, без checkout, фильтров и подмодулей."""
    root = CACHE / "snapshots" / family / sha
    paths = SOURCES[family][1:]
    listing = git(family, "ls-tree", "-r", sha, "--", *paths).decode()
    files = {}
    for entry in listing.splitlines():
        info, path = entry.split("\t", 1)
        mode, kind, oid = info.split()
        if path not in paths or mode not in ("100644", "100755") or kind != "blob":
            raise ValueError(entry)
        files[path] = oid
    if set(files) != set(paths):
        raise ValueError((family, sha, "missing source", set(paths) - files.keys()))
    hashes = {}
    for path in paths:
        raw = git(family, "cat-file", "blob", files[path])
        dest = root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            if dest.read_bytes() != raw:
                raise ValueError(f"Изменён кэш {dest}")
        else:
            dest.write_bytes(raw)
        hashes[path] = digest(raw)
    return hashes


def describe(family, revision):
    """Проверка непосредственного родителя, дат и путей изменения для каждой пары."""
    log = git(family, "log", "-1", "--format=%H %P %cs", revision).decode()
    new, old, date = log.split()
    paths = git(family, "diff", "--name-only", old, new, "--", *SOURCES[family][2:])
    if not paths:
        raise ValueError(f"Нет изменений в исполняемых файлах {revision}")
    return dict(new_sha=new, old_sha=old, commit_date=date, changed=paths.decode().splitlines())


def restore(meta):
    family = meta["family"]
    repo = CACHE / "repos" / family
    if not repo.exists():
        repo.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "-c", "credential.helper=", "clone", "--bare", "--quiet",
             url(family) + ".git", repo],
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, check=True, timeout=180,
        )
    head = meta["head_at_screen"]
    roots = git(family, "rev-list", "--max-parents=0", head).decode().splitlines()
    history = set(git(family, "rev-list", head).decode().splitlines())
    if roots != meta["roots"] or not set(meta["files"]) <= history:
        raise ValueError(f"{family}: история Git не соответствует манифесту")
    for event in meta["events"]:
        for key, value in describe(family, event["new_sha"]).items():
            if value != event[key]:
                raise ValueError((family, event["event"], key))
    for sha, expected in meta["files"].items():
        if export(family, sha) != expected:
            raise ValueError((family, sha, "SHA-256"))
    print(f"{family}: {len(meta['events'])} pairs, {len(meta['files'])} snapshots OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", choices=("dev", "heldout"))
    for entry in manifests(parser.parse_args().split):
        restore(entry)
