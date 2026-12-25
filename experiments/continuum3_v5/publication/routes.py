"""Убрать повторяемые ID замеров IV, но не значения или результаты проверок.

В каждом проекте исходные строки запечатаны ДО упаковки. Восстановление обязано
вернуть исходный SHA проекта с точностью до перестановки строк. В архиве нет
файловой распаковки входных путей или исполнения данных.
"""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
import json


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode()


def transform(row, *, expand):
    for branch, run in row["runs"].items():
        last = None
        for step, reading in enumerate(run["measured"], 1):
            identity = [row["project"], row["case"], row["view"], branch, step,
                        reading["probe"], reading["status"], reading["reserve"]]
            last = sha256(encode(identity)).hexdigest()
            field(reading, "receipt", last, expand)
        if run["proposed"] is not None:
            if last is None:
                raise ValueError("proposal without receipt")
            field(run["proposed"], "basis", last, expand)
    return encode(row) + b"\n"


def field(record, key, expected, expand):
    if expand:
        if key in record:
            raise ValueError("ambiguous encoding")
        record[key] = expected
    elif record.pop(key) != expected:
        raise ValueError("receipt mismatch")


def convert(source, manifest, output, *, expand):
    checks = json.loads(manifest.read_bytes())
    with ZipFile(source) as inp, ZipFile(output, "x") as out:
        names = sorted(p + ".jsonl" for p in checks)
        if not names or sorted(inp.namelist()) != names:
            raise ValueError("project roster mismatch")
        for name in names:
            project = name.removesuffix(".jsonl")
            if not project.isalnum():
                raise ValueError("unsafe project ID")
            lines = sorted(inp.read(name).splitlines(keepends=True))
            transformed = []
            seen = set()
            for line in lines:
                row = json.loads(line)
                if row["project"] != project or row["case"] in seen or encode(row) + b"\n" != line:
                    raise ValueError("unexpected project, duplicate or noncanonical record")
                seen.add(row["case"])
                transformed.append(transform(row, expand=expand))
            transformed.sort()
            original = transformed if expand else lines
            if sha256(b"".join(original)).hexdigest() != checks[project]:
                raise ValueError("project fingerprint mismatch: " + project)
            # В IV зафиксирован хеш всего ZIP: не подменять код ОС создателя
            # локальным значением ZipInfo при упаковке или восстановлении.
            entry = ZipInfo(name)
            entry.create_system = inp.getinfo(name).create_system
            out.writestr(entry, b"".join(transformed), compress_type=ZIP_DEFLATED,
                         compresslevel=2 if expand else 6)
    return len(checks)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("pack", "restore"))
    for filename in ("source", "manifest", "output"):
        parser.add_argument(filename, type=Path)
    args = parser.parse_args()
    print(convert(args.source, args.manifest, args.output, expand=args.operation == "restore"))
