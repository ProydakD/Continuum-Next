"""Сверка пломбы, выдача только разрешённой части готового корпуса (не живая регенерация)."""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path


INPUTS = {f"corpus/oracle/heldout/{name}.jsonl" for name in ("a_cards", "a_checks", "c_graphs")}
KEYS = {f"corpus/oracle/heldout/{name}_key.jsonl" for name in "abc"}
RAW = {f"raw/oracle/heldout/{name}.jsonl" for name in ("capture", "executions", "store")}
MANIFEST = "registration/oracle_heldout.sha256"


def checksums(root):
    pairs = [line.split("  ", 1) for line in (root / MANIFEST).read_text("utf-8").splitlines()]
    result = {name: checksum for checksum, name in pairs}
    if len(result) != len(pairs) or set(result) != INPUTS | KEYS | RAW:
        raise ValueError("изменён состав манифеста")
    return result


def release(root, sealed, mode):
    expected = checksums(root)
    if mode == "verify":
        paths, sealed = expected, root
    elif mode == "inputs":
        paths = INPUTS
    elif mode == "keys":
        paths = KEYS | RAW
        for path in INPUTS:
            if sha256((root / path).read_bytes()).hexdigest() != expected[path]:
                raise ValueError("входы ещё не выпущены или изменены")
    else:
        raise ValueError(mode)

    verified = {}
    for path in sorted(paths):
        content = (sealed / path).read_bytes()
        if sha256(content).hexdigest() != expected[path]:
            raise ValueError(f"не совпадает SHA-256: {path}")
        target = root / path
        if target.exists() and target.read_bytes() != content:
            raise FileExistsError(path)
        verified[target] = content
    if mode != "verify":
        for target, content in verified.items():
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as out:
                    out.write(content)
            if target.read_bytes() != content:
                raise ValueError(target)
    return len(verified)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["inputs", "keys", "verify"])
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    if args.mode != "verify" and args.source is None:
        parser.error("для раскрытия требуется --source")
    count = release(Path.cwd(), args.source, args.mode)
    print(f"{args.mode}: {count} файлов, SHA-256 OK")
