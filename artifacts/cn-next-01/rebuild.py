"""Восстановление уже раскрытых проверок, только в НОВОМ внешнем каталоге."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import zipfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CHECKS = HERE / "checks"


def load(path):
    return json.loads(path.read_bytes())


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def digest(raw):
    return sha256(raw).hexdigest()


def verify(actual, expected, what):
    if actual != expected:
        raise ValueError(f"{what}: expected {expected}, found {actual}")


def save(parent, relative, raw):
    path = (parent / relative).resolve()
    if not path.is_relative_to(parent) or ".env" in path.parts or ".git" in path.parts:
        raise ValueError("unexpected path")
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("xb") as stream:
        stream.write(raw)


def git_archive(folder, state, inputs):
    metadata = load(CHECKS / (state + ".json"))
    revision = inputs[state]
    verify(metadata["revision"], revision, state)
    archive = folder / (state + ".zip")
    subprocess.run(["git", "archive", "--format=zip", "-o", archive, revision], check=True, cwd=REPO)
    verify(digest(archive.read_bytes()), metadata["sha256"], state + ".zip")
    with zipfile.ZipFile(archive) as source:
        for record in source.infolist():
            if not record.is_dir():
                save(folder / state, record.filename, source.read(record))
    save(folder, state + ".json", packed(metadata) + b"\n")
    print(state, metadata["tree"], flush=True)


def restore(folder, state, previous):
    meta = load(CHECKS / (state + ".json"))
    files = meta.pop("changes", None)
    if files is None:
        files = meta.pop("hashes")
    else:
        with zipfile.ZipFile(folder / "start.zip") as source:
            for record in source.infolist():
                if not record.is_dir() and record.filename not in files:
                    save(folder / state, record.filename, source.read(record))
    for name in sorted(files):
        key = state + "/" + name
        raw = previous.read(key) if key in previous.namelist() else (REPO / name).read_bytes()
        verify(digest(raw), files[name], key)
        save(folder / state, name, raw)
    base = folder / state
    hashes = {p.relative_to(base).as_posix(): digest(p.read_bytes()) for p in base.rglob("*") if p.is_file()}
    verify(len(hashes), meta["files"], state)
    if "manifest_sha256" in meta:
        verify(digest(packed(hashes)), meta["manifest_sha256"], state + ":manifest")
    product = {p: v for p, v in hashes.items() if p.startswith("continuum_next/") and p.endswith(".py")}
    verify(digest(packed(product)), meta["product_sha256"], state + ":core")
    save(folder, state + ".json", packed(dict(meta, hashes=hashes)) + b"\n")
    print(state, meta["product_sha256"], len(hashes), flush=True)


def restore_e5(folder):
    # Отложить судью и результаты. Использовать **старый** планировщик из start, не из C2.
    manifest = load(HERE / "e5/long/own/manifest.json")
    for name, expected in manifest["sources"].items():
        root = folder / "start" if name.startswith("continuum_next/") else REPO
        content = (root / name).read_bytes()
        verify(digest(content), expected, name)
        save(folder / "e5", name, content)
    for name in ("plan.json", "e5/design.json"):
        save(folder / "e5", HERE.relative_to(REPO) / name, (HERE / name).read_bytes())
    print("e5", manifest["arms"]["experience"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    folder = parser.parse_args().directory.resolve()
    if folder.is_relative_to(REPO):
        parser.error("Choose a fresh directory outside the repository")
    folder.mkdir(parents=True, exist_ok=False)
    plan = load(HERE / "plan.json")
    verify(digest((HERE / "plan.json").read_bytes()),
           "3f9e9291e57735114f76e168e2321a1a2152018440e90a1902a2bc066856f5bd", "plan")
    for state in ("base", "start"):
        git_archive(folder, state, plan["inputs"])
    previous = CHECKS / "prior-versions.zip"
    verify(digest(previous.read_bytes()), "0c4e9335cc3904ae90475238dfd5441e7839497ed137dfea357d775dc199d86a",
           previous.name)
    with zipfile.ZipFile(previous) as archive:
        for state in ("candidate01", "candidate02", "r2-candidate"):
            restore(folder, state, archive)
    restore_e5(folder)


if __name__ == "__main__":
    main()
