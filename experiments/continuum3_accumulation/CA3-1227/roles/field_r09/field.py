"""Доступ к зафиксированному r09. Только стандартная библиотека и чтение объектов Git."""
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
OUT = LAB / "private/field_r09"
RESERVE = LAB / "private/reserve_2/r09"
BARE = LAB / "private/reserve_2/git/r09.git"
INPUTS = "86383b23b32aced175a3982d2ada57692f16733836fb59e36b354d7f0df386dd"
ENV = dict(SystemRoot=r"C:\Windows", PATH=r"C:\Windows\System32;C:\Program Files\Git\cmd",
           HOME=str(OUT), GIT_CONFIG_GLOBAL="NUL", GIT_CONFIG_NOSYSTEM="1",
           GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="", GIT_OPTIONAL_LOCKS="0",
           GIT_NO_REPLACE_OBJECTS="1", TEMP=str(OUT), TMP=str(OUT))


def sha(body):
    return hashlib.sha256(body).hexdigest()


def encode(row):
    return json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode() + b"\n"


def read(path):
    return json.loads(path.read_bytes())


def rows(path):
    with path.open("rb") as source:
        for line in source:
            yield json.loads(line)


def put(path, content):
    assert OUT in path.parents or HERE in path.parents
    if path.exists():
        if path.read_bytes() != content:
            raise ValueError(f"{path.name}: differs from historical record")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as dest:
            dest.write(content)


def save(path, obj):
    put(path, json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True).encode() + b"\n")


def ledger(path, records):
    put(path, b"".join(map(encode, records)))


def source(name):
    return list(rows(RESERVE / (name + ".jsonl")))


def strict():
    return list(reversed(source("earlier_than_pr")))


def check_inputs():
    assert __debug__ and sha((HERE / "inputs.json").read_bytes()) == INPUTS
    hashes = read(HERE / "inputs.json")["sha256"]
    for path, digest in hashes.items():
        assert sha((LAB / path).read_bytes()) == digest, path
    original = read(LAB / "roles/reserve_2/private-manifest.json")["r09"]
    for row in original:
        if row["path"].startswith("r09/"):
            assert hashes["private/reserve_2/" + row["path"]] == row["sha256"]
    assert git("rev-parse", "HEAD").strip().decode() == read(RESERVE / "git.json")["head"]


def git(*args, request=None):
    assert args[0] in ("rev-parse", "ls-tree", "log", "cat-file", "diff-tree")
    cmd = ["git", "-c", "credential.helper=", "-c", "core.hooksPath=NUL", "-c", "gc.auto=0",
           "-c", "core.attributesFile=NUL", "--git-dir=" + str(BARE), *args]
    return subprocess.run(cmd, check=True, input=request, cwd=OUT, env=ENV,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout


def objects(names, kind="blob", chunk=64):
    names = list(dict.fromkeys(names))
    for pos in range(0, len(names), chunk):
        batch = names[pos:pos + chunk]
        assert all(re.fullmatch(r"[a-f0-9]{40}(?::[a-zA-Z0-9_/.-]+)?", v) for v in batch)
        query = b"".join(v.encode() + b"\n" for v in batch)
        data = io.BytesIO(git("cat-file", "--batch", request=query))
        for name in batch:
            oid, typ, size = data.readline().decode().split()
            assert typ == kind and (":" in name or name == oid)
            blob = data.read(int(size))
            assert data.read(1) == b"\n"
            assert hashlib.sha1(f"{typ} {size}\0".encode() + blob, usedforsecurity=False).hexdigest() == oid
            yield name, blob
        assert data.read(1) == b""


def patches(cards):
    query = "".join(f"{r['next_rev']} {r['pre_rev']}\n" for r in cards).encode()
    records = re.split(rb"(?m)^([a-f0-9]{40})\n(?=diff --git )",
                       git("diff-tree", "--stdin", "--no-ext-diff", "--no-textconv", "--no-renames",
                           "--full-index", "--diff-algorithm=myers", "--no-color", "--no-indent-heuristic",
                           "-p", "-U3", request=query))
    assert not records[0] and len(records) == 1 + 2 * len(cards)
    for card, rev, patch in zip(cards, records[1::2], records[2::2], strict=True):
        assert card["next_rev"] == rev.decode() and card["patch_sha256"] == sha(patch)
        yield patch


def blocks(patch):
    for section in re.split(rb"(?m)^diff --git ", patch)[1:]:
        header, delta = section.split(b"\n", 1)
        path, other = header.decode().split(" b/", 1)
        assert path == "a/" + other and ".." not in other
        yield other, delta
