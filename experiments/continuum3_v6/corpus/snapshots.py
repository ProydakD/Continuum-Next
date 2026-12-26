"""Точечный экспорт проверенных Git-ревизий без checkout и запуска исходников."""

import hashlib
import json
import re
import subprocess
from pathlib import Path


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as target:
        target.write(encoded(value))


def checked_path(name):
    if (not re.fullmatch(r"[\w./-]+", name, re.ASCII) or
            any(not part or part.startswith(".") or part.endswith(".")
                for part in name.split("/"))):
        raise ValueError(f"Недопустимый путь: {name!r}")
    return name


def link(path):
    stat = path.lstat()
    return path.is_symlink() or bool(getattr(stat, "st_file_attributes", 0) & 0x400)


def snapshot(path):
    """Снимок — SHA-256 канонического словаря {относительный путь: SHA-256}."""
    if not path.is_dir() or link(path):
        raise ValueError("Ожидался каталог исходников")
    hashes = {}
    seen = set()
    for entry in path.rglob("*"):
        if link(entry):
            raise ValueError("Ссылка в дереве")
        if entry.is_dir():
            continue
        name = checked_path(entry.relative_to(path).as_posix())
        if not entry.is_file() or name.casefold() in seen:
            raise ValueError("Имя неоднозначно или не файл")
        seen.add(name.casefold())
        hashes[name] = digest(entry.read_bytes())
    if not {"LICENSE", "index.js", "package.json"} <= hashes.keys():
        raise ValueError("Неполная проекция")
    return digest(encoded(hashes))


def git(repo, *args, stdin=None):
    return subprocess.run(["git", "-C", str(repo), "--no-replace-objects", *args],
                          input=stdin, check=True, stdout=subprocess.PIPE).stdout


def export(repo: Path, revision: str, dest: Path, roots: list[str]):
    """Импорт CommonJS/ESM без внешних модулей из доверенного локального bare-экспорта."""
    if not re.fullmatch("[a-f0-9]{40}", revision):
        raise ValueError("Нужен полный Git SHA")
    names = [checked_path(n) for n in roots]
    listing = git(repo, "ls-tree", "-r", "-z", revision, "--",
                  "index.js", "LICENSE", "package.json", *names)
    files = {}
    seen = set()
    for line in listing.split(b"\0"):
        if not line:
            continue
        meta, name = line.decode().split("\t", 1)
        mode, kind, oid = meta.split()
        name = checked_path(name)
        if (mode not in {"100644", "100755"} or kind != "blob" or
                name.casefold() in seen or
                not (name.endswith(".js") or name in {"LICENSE", "package.json"})):
            raise ValueError(f"Неожиданный файл {name!r}")
        files[name] = oid
        seen.add(name.casefold())
    if not {"LICENSE", "index.js", "package.json"} <= files.keys():
        raise ValueError("Отсутствует лицензия, манифест или точка входа")
    stream = git(repo, "cat-file", "--batch",
                 stdin=b"".join(oid.encode() + b"\n" for oid in files.values()))
    dest.mkdir(parents=True, exist_ok=False)
    for name, oid in files.items():
        header, stream = stream.split(b"\n", 1)
        actual, kind, length = header.decode().split()
        size = int(length)
        if actual != oid or kind != "blob" or stream[size:size+1] != b"\n":
            raise ValueError("Неверный ответ cat-file")
        data = stream[:size]
        stream = stream[size+1:]
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if name == "package.json":
            package = json.loads(data)
            if package.get("dependencies") or package.get("optionalDependencies"):
                raise ValueError("Нужны внешние зависимости")
            data = encoded({"type": package.get("type", "commonjs")}) + b"\n"
        with path.open("xb") as target:
            target.write(data)
    if stream:
        raise ValueError("Лишние байты в ответе cat-file")
    return snapshot(dest)
