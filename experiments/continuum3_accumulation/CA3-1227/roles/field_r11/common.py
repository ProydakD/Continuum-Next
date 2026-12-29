"""Read-only input handling for the r11 custodian. No repository imports."""
from datetime import datetime, UTC
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
POOL = ROOT / "private/reserve_2/r11"
REPO = ROOT / "private/reserve_2/git/r11.git"
PRIVATE = ROOT / "private/field_r11"
BASELINES = "tests/baselines/reference/"
COMPILER = "src/compiler/"
HEX = re.compile(r"[0-9a-f]{40}")
SAFE = re.compile(r"[A-Za-z0-9._/-]+")
FILE = re.compile(r"tests/cases/(?:compiler|conformance)/[\w/.-]+\.tsx?")
TOPIC = re.compile(
    r"(?i)\b(?:credential\w*|cookies?|authorization|authentication|bypass|captcha|"
    r"crypt\w*|secret\w*|attack\w*|vulnerab\w*|exploit\w*|password\w*|login|"
    r"phishing|malware|xss|security|token\s*leak|ssh|ssl|tls|apikey|"
    r"biolog\w*|medic\w*|weapon\w*|sockets?|server|http\w*|ws[s]?://|"
    r"fetch|ajax|webhook|email|runInNewContext|child_process|execFile|"
    r"process\.(?:env|exec\w*)|webassembly|wasm|[a-z0-9._+-]+@[a-z0-9.-]+\.[a-z]+)\b"
)


def clean_env():
    return {k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR", "PATHEXT") if k in os.environ}


def git(*args, request=b""):
    assert args[0] in {"log", "cat-file", "rev-parse", "diff", "ls-tree"}
    env = dict(clean_env(), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1")
    return subprocess.check_output(
        ["git", "--no-pager", "--git-dir=" + str(REPO), *args], env=env, input=request, cwd=HERE
    )


def now():
    return datetime.now(UTC).isoformat()


def sha(data):
    return sha256(data).hexdigest()


def encode(record):
    return (json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def save(path, data):
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError(f"refusing to alter frozen file {path.name}")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as f:
            f.write(data)


def series(path, items):
    save(path, b"".join(map(encode, items)))


def lines(name, folder=POOL):
    return [json.loads(row) for row in (folder / (name + ".jsonl")).read_bytes().splitlines()]


def read(path):
    return json.loads(path.read_bytes())


def fixtures(card):
    return [p for p in card["test_paths"] if FILE.fullmatch(p)]


def check_path(path):
    assert SAFE.fullmatch(path) and not path.startswith("/") and not {"", ".", ".."} & set(path.split("/"))
    return path


def batch(specs, contents=False):
    specs = list(dict.fromkeys(specs))
    for spec in specs:
        rev, sep, path = spec.partition(":")
        assert HEX.fullmatch(rev)
        if sep:
            check_path(path)
    if not specs:
        return {}
    args = "--batch" if contents else "--batch-check"
    stream = io.BytesIO(git("cat-file", args, request="".join(s + "\n" for s in specs).encode()))
    found = {}
    for spec in specs:
        line = stream.readline().decode().strip()
        if line == spec + " missing":
            continue
        oid, kind, size = line.split()
        assert kind == "blob" and HEX.fullmatch(oid) and (":" in spec or oid == spec)
        if contents:
            value = stream.read(int(size))
            assert stream.read(1) == b"\n"
        else:
            value = {"oid": oid, "bytes": int(size)}
        found[spec] = value
    assert not stream.read(1)
    return found


def public_key(card):
    return sha(("custodian-r11-3:" + card["id"]).encode())[:20]


def registered():
    for path, digest in read(HERE / "registration.json")["sha256"].items():
        assert sha((ROOT / path).read_bytes()) == digest, path


def project_scope(values):
    return [k for k in values if not TOPIC.search(k)]
