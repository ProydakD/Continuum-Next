"""Публичные примеры IV/1 и проверка разрешённой области патча."""

import json
from pathlib import Path
import stat

from .sandbox import MAX_TREE, digest, encode, observe


EXAMPLES = {
    "iv-01": (
        {"op": "coerce", "args": ["1.0.0-alpha.12ab", {"includePrerelease": True}]},
        "1.0.0-alpha.12ab",
    ),
    "iv-02": ({"op": "subset", "args": ["^10.2.0-beta.2", "^10.2.0-beta.1"]}, True),
    "iv-03": (
        {"op": "source", "parent": "parent", "args": ["sub", "--common", "child"]},
        {"value": "parent", "local": "cli"},
    ),
    "iv-04": (
        {"op": "values", "option": "--tag <值...>", "args": ["--tag", "one", "two"]},
        {"options": {"tag": ["one", "two"]}, "args": []},
    ),
}


def tree_hash(files):
    return digest(encode({name: digest(raw) for name, raw in files.items()}))


def read_tree(root):
    # Не разыменовывать симлинки/Windows junction, не читать git-историю и .env.
    pending = [root]
    files = {}
    total = 0
    while pending:
        path = pending.pop()
        info = path.lstat()
        if path.is_symlink() or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("linked file")
        if path.name.lower() == ".git" or path.name.lower().startswith(".env"):
            raise ValueError("not a sanitized export")
        if stat.S_ISDIR(info.st_mode):
            pending.extend(path.iterdir())
            continue
        total += info.st_size
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or total > MAX_TREE:
            raise ValueError("not an isolated small file")
        files[path.relative_to(root).as_posix()] = path.read_bytes()
    return files


def load_cases(index_dir):
    index = json.loads((index_dir / "index.json").read_bytes())
    if index["schema"] != "IV/1":
        raise ValueError("wrong schema")
    cases = {}
    for item in index["cases"]:
        case = item["case"]
        if case in cases or case not in EXAMPLES or item["split"] not in ("dev", "check"):
            raise ValueError("unsupported, duplicate or unregistered case")
        files = read_tree(index_dir / case)
        if tree_hash(files) != item["snapshot"]:
            raise ValueError("snapshot drift")
        cases[case] = item, files
    if not cases:
        raise ValueError("empty corpus")
    return cases


def apply_patch(files, patch):
    if not isinstance(patch, dict):
        raise ValueError("patch type")
    current = files.copy()
    for name, text in patch.items():
        if name not in files or not name.endswith(".js") or not isinstance(text, str):
            raise ValueError("outside authorized .js files")
        current[name] = text.encode("utf-8")
    if sum(map(len, current.values())) > MAX_TREE:
        raise ValueError("patched tree too large")
    return current


def visible(index_dir: Path, case: str, patch: dict[str, str]) -> bool:
    _, files = load_cases(index_dir)[case]
    probe, expected = EXAMPLES[case]
    measurement = observe(apply_patch(files, patch), [probe])
    return encode(measurement.get("values")) == encode([expected])
