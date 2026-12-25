"""Восстановление упорядоченных назначений III без тел запросов, сети и ключа."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import json
import lzma

from .routes import encode


def digest(obj):
    return sha256(encode(obj)).hexdigest()


def assignments(directory):
    meta = json.loads((directory / "columns.json").read_bytes())
    columns = meta["columns"]
    if (len(columns) != 18 or len(set(map(tuple, columns))) != 18
            or set(meta["models"]) != {"primary", "replication"}):
        raise ValueError("invalid branch metadata")
    seen = set()
    with lzma.open(directory / "projects.jsonl.xz", "rb") as stream:
        for i, record in enumerate(map(json.loads, stream)):
            block, project, case, m0, m1 = record
            if (block != f"b{i // 166:04d}" or project in seen
                    or sorted(m0) != list(range(18)) or sorted(m1) != list(range(18))):
                raise ValueError("unexpected project, block or mirror")
            seen.add(project)
            for world, order in (("m0", m0), ("m1", m1)):
                for number in order:
                    role, branch = columns[number]
                    identity = dict(study="III", project=project, world=world, branch=branch,
                                    role=role, repeat=0, step=0)
                    model = meta["models"][role]
                    key = digest([meta["series"], identity, model])
                    yield dict(**identity, case=case, block=block, model=model, assignment_id=key)
    if len(seen) != meta["projects"] or len(seen) * 36 != meta["assignments"]:
        raise ValueError("incomplete allocation")


def verify(directory, target=None):
    header = json.loads((directory / "columns.json").read_bytes())
    count = 0
    fingerprint = sha256()
    for row in assignments(directory):
        line = encode(row) + b"\n"
        fingerprint.update(line)
        if target is not None:
            target.write(line)
        count += 1
    if fingerprint.hexdigest() != header["expanded_sha256"]:
        raise ValueError("assignment order or version changed")
    return count


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    cli.add_argument("--output", type=Path, help="new plain JSONL; no output file by default")
    args = cli.parse_args()
    if args.output:
        with args.output.open("xb") as file:
            print(verify(args.directory, file))
    else:
        print(verify(args.directory))
