"""Изменяем исключительно независимые копии в TEMP. Ни одной правки оригинала."""
import gzip
from pathlib import Path
import shutil
import sys

from replay import call, encode, inventory, read, sha


def run(root):
    pristine = inventory(root, "open")
    before = sha((root / "open/result.json").read_bytes())
    call(root, "run", "open", failure="use resume, not run")
    replayed = call(root, "resume", "open", "--jobs", "2")
    assert replayed["sha256"] == before and replayed["verified"] == 24

    def case(name, file="block-00.json.gz"):
        return shutil.copytree(root / "open", root / name) / "records" / file

    def write(path, row):
        path.write_bytes(gzip.compress(encode(row) + b"\n", compresslevel=5, mtime=0))

    def seal(row, key):
        del row[key]
        row[key] = sha(encode(row))

    path = case("modified")
    row = read(path)
    row["data"][0]["steps"][0]["observation"]["y"] += 1
    write(path, row)
    call(root, "audit", "modified", failure="record drift")
    call(root, "resume", "modified", failure="record drift")

    path = case("modified-proof")
    seal(row, "checksum")
    write(path, row)
    call(root, "audit", "modified-proof", failure="unexpected observation")

    path = case("missing")
    path.unlink()
    call(root, "audit", "missing", failure="incomplete series")
    call(root, "resume", "missing", failure="incomplete series")

    path = case("truncated")
    path.write_bytes(path.read_bytes()[:-12])
    call(root, "audit", "truncated", failure="end-of-stream")

    path = case("duplicate")
    shutil.copyfile(path, path.with_name("block-08.json.gz"))
    call(root, "audit", "duplicate", failure="unexpected trial")

    path = case("changed-event", "history-00.json.gz")
    row = read(path)
    row["data"]["snapshots"]["H24"]["receipt"]["events"][2]["payload"]["result"] += "!"
    seal(row["data"], "sha256")
    seal(row, "checksum")
    write(path, row)
    call(root, "audit", "changed-event", failure="event chain mismatch")
    assert pristine == inventory(root, "open") and before == sha((root / "open/result.json").read_bytes())


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
