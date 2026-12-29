"""Закрытые пробы SQLFluff: все обращения к проекту через исторический bridge."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
PRIVATE = LAB / "private" / HERE.name
BRIDGE = HERE.parent / "bridge_p02"
sys.path.insert(0, str(BRIDGE))
import bridge

if Path(bridge.__file__).resolve() != BRIDGE / "bridge.py":
    raise RuntimeError("p02 requires a dedicated process")

TARGET = "src/sqlfluff/api/simple.py"


def digest(raw):
    return sha256(raw).hexdigest()


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def fetch(directory, key):
    if not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("Invalid content key")
    raw = (directory / (key + ".json")).read_bytes()
    if digest(raw) != key:
        raise RuntimeError("Probe content changed")
    return json.loads(raw)


def inventory(version=None):
    if version is None:
        version = (HERE / "CURRENT").read_text("ascii").strip()
    manifest = fetch(HERE / "revisions", version)
    if manifest["api"] != digest(Path(__file__).read_bytes()):
        raise RuntimeError("Probe runtime changed; rebind before testing")
    return manifest["rows"]


def keys() -> list[str]:
    return [row["key"] for row in inventory()]


def _lookup(key):
    for row in inventory():
        if row["key"] == key:
            return row
    raise KeyError(key)


def file_digest(files):
    return digest(encode({name: digest(raw) for name, raw in files.items()}))


def snapshot(row):
    files = bridge.visible(row["base_key"])
    if file_digest(files) != row["files"]:
        raise RuntimeError("Historical inputs changed")
    return files


def _check_base(row):
    info = bridge.describe(row["base_key"])
    if info["pre_rev"] != row["rev"] or info["environment"] != row["environment"]:
        raise RuntimeError("Snapshot changed")
    return info


def visible(key: str) -> dict[str, bytes]:
    return snapshot(_lookup(key))


def public(key: str, edits: dict[str, bytes], extra: str = "") -> dict:
    row = _lookup(key)
    _check_base(row)
    snapshot(row)
    return bridge.public(row["base_key"], edits, extra)


def _bundle(row):
    package = fetch(PRIVATE / "judges", row["judge"])
    if package["files"] != row["files"] or package["environment"] != row["environment"]:
        raise RuntimeError("Judge belongs to a different snapshot")
    return package


def describe(key: str) -> dict:
    row = _lookup(key)
    info = _check_base(row)
    package = _bundle(row)
    if digest(package["task"].encode()) != row["task"]:
        raise RuntimeError("Probe description changed")
    return info | {"task": package["task"], "judge": row["judge"], "origin": row["origin"]}


def assess(row, edits):
    _check_base(row)
    snapshot(row)
    package = _bundle(row)
    report = bridge.check(row["base_key"], edits, package["script"])
    matches = re.findall(r"^P02:([a-z0-9,-]+)$", report["output"], re.M)
    if (len(matches) != 1 or len(matches[0].split(",")) != 3):
        if not edits:
            raise RuntimeError("No verifiable result on baseline")
        return {"success": 0, "reason": "candidate_error",
                "evidence": {"attempts": 0, "output_hash": digest(report["output"].encode())}}
    results = matches[0].split(",")
    stable = len(set(results)) == 1
    passed = results == ["ok"] * 3 and report["ok"]
    if not edits and results != ["missing"] * 3:
        raise RuntimeError("Unexpected baseline")
    return {"success": int(passed), "reason": "pass" if passed else "mismatch" if stable else "unstable",
            "evidence": {"attempts": 3, "checks": package["checks"], "results": results, "stable": stable}}


def judge(key: str, edits: dict[str, bytes]) -> dict:
    return assess(_lookup(key), edits)
