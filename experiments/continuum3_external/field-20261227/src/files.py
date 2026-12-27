"""Small shared format layer: strict JSON and write-once measurement records."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL = "gpt-6.3-astra"
CONFIG = {"model": MODEL, "reasoning_effort": "xhigh", "fork_turns": "none"}
SEED = "cn3/274/20261227/external"


def utc(ts=None):
    value = datetime.now(timezone.utc) if ts is None else datetime.fromtimestamp(ts, timezone.utc)
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def canonical(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"duplicate field {key}")
        result[key] = value
    return result


def invalid(name):
    raise ValueError(name)


def parse(text):
    return json.loads(text, object_pairs_hook=unique, parse_constant=invalid)


def read(path):
    return parse(Path(path).read_bytes())


def rows(path):
    return [parse(line) for line in Path(path).read_bytes().splitlines()]


def sha(value):
    if isinstance(value, Path):
        value = value.read_bytes()
    if not isinstance(value, (str, bytes)):
        value = canonical(value)
    return sha256(value if isinstance(value, bytes) else value.encode()).hexdigest()


def write(path, content, *, replace=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(content, bytes):
        content = content.encode()
    if not replace and path.is_file() and path.read_bytes() == content:
        return
    with path.open("wb" if replace else "xb") as dest:
        dest.write(content)


def dump(path, value, *, replace=False):
    body = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2)
    write(path, body + "\n", replace=replace)


def jsonl(path, records, *, replace=False):
    write(path, "".join(canonical(record) + "\n" for record in records), replace=replace)


def oracle_file(split, name):
    return ROOT / "corpus" / "oracle" / split / (name + ".jsonl")


def oracle(split, name, *, role=None):
    return [r for r in rows(oracle_file(split, name)) if not role or r["role"] == role]


def ref(path):
    return Path(path).resolve().relative_to(ROOT).as_posix()
