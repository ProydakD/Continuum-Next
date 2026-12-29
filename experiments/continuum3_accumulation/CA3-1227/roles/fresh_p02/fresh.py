"""Закрытые прикладные пробы p02. Исходники продукта здесь только читаются."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
PRIVATE = LAB / "private" / HERE.name
BRIDGE = HERE.parent / "bridge_p02"
VARIANTS = ("reference", "alternative", "wrong")
OUTCOMES = ("ok", "absent", "behavior", "mutation", "parse", "api", "error", "timeout")


def digest(raw):
    return sha256(raw).hexdigest()


def encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _load(folder, key):
    if not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("Invalid material key")
    raw = (folder / (key + ".json")).read_bytes()
    if digest(raw) != key:
        raise RuntimeError("Registered material has changed")
    return json.loads(raw)


def _bridge():
    # Keep one project per process, as in the original probe adapter.
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(BRIDGE))
    try:
        import bridge
        import p02_io
    finally:
        sys.path.pop(0)
        sys.dont_write_bytecode = previous
    for module in (bridge, p02_io):
        if Path(module.__file__).resolve().parent != BRIDGE:
            raise RuntimeError("Use a separate p02 process")
    return bridge


def _registration():
    revision = (HERE / "CURRENT").read_text("ascii").strip()
    reg = _load(HERE / "registrations", revision)
    if reg["api"] != digest(Path(__file__).read_bytes()):
        raise RuntimeError("Unregistered API")
    if reg["cards"] != digest((HERE / "cards.jsonl").read_bytes()):
        raise RuntimeError("Index differs from registration")
    if reg["base"]["bridge"] != (BRIDGE / "CURRENT").read_text("ascii").strip():
        raise RuntimeError("Bridge has moved")
    return reg


def keys() -> list[str]:
    return [row["key"] for row in _registration()["rows"]]


def _binding(key):
    reg = _registration()
    for row in reg["rows"]:
        if row["key"] == key:
            return reg["base"], row
    raise KeyError(key)


def _info(base):
    info = _bridge().describe(base["key"])
    fixed = {field: value for field, value in info.items() if field not in ("task", "origin", "judge")}
    if digest(encode(fixed)) != base["description"]:
        raise RuntimeError("Source environment or interface differs")
    return fixed


def _package(base, row):
    body = _load(PRIVATE / "objects", row["judge"])
    if (body["base"] != digest(encode(base)) or digest(body["task"].encode()) != row["task"]
            or digest(body["script"].encode()) != row["script"] or body["checks"] != row["checks"]):
        raise RuntimeError("Assessment does not match this registration")
    return body


def describe(key: str) -> dict:
    base, row = _binding(key)
    body = _package(base, row)
    return dict(_info(base), task=body["task"], origin="authored:sqlfluff/" + key, judge=row["judge"])


def _snapshot(base):
    _info(base)
    files = _bridge().visible(base["key"])
    if digest(encode({name: digest(raw) for name, raw in files.items()})) != base["files"]:
        raise RuntimeError("Files differ from registered snapshot")
    return files


def visible(key: str) -> dict[str, bytes]:
    base, _ = _binding(key)
    return _snapshot(base)


def public(key: str, edits: dict[str, bytes], extra: str = "") -> dict:
    base, _ = _binding(key)
    _snapshot(base)
    return _bridge().public(base["key"], edits, extra)


def reference(key: str, variant: str) -> dict[str, bytes]:
    base, row = _binding(key)
    if variant not in VARIANTS:
        raise KeyError(variant)
    content = _load(PRIVATE / "objects", row["variants"][variant]["edits"])
    files = _snapshot(base)
    allowed = _info(base)["allowed"]
    changes = {name: raw.encode() for name, raw in content.items()}
    if not changes or any(name not in allowed or files[name] == raw for name, raw in changes.items()):
        raise RuntimeError("Invalid registered edit")
    return changes


def _outcomes(report):
    prefix, _, values = report["output"].partition(":")
    statuses = values.split(",")
    if prefix != "F02" or len(statuses) != 3 or not set(statuses) <= set(OUTCOMES):
        return []
    return statuses


def _assess(key, edits):
    base, row = _binding(key)
    body = _package(base, row)
    _snapshot(base)
    report = _bridge().check(base["key"], edits, body["script"])
    statuses = _outcomes(report)
    stable = len(set(statuses)) == 1
    passed = report["ok"] and statuses == ["ok"] * 3
    if not statuses or set(statuses).intersection({"error", "timeout"}):
        reason = "candidate_error"
    elif not stable:
        reason = "unstable"
    else:
        reason = "pass" if passed else "mismatch"
    evidence = {"attempts": len(statuses), "checks": body["checks"], "stable": stable,
                "receipt": digest(encode(report))}
    return {"success": int(passed), "reason": reason, "evidence": evidence}, report


def judge(key: str, edits: dict[str, bytes]) -> dict:
    verdict, report = _assess(key, edits)
    if not edits and (_outcomes(report) != ["absent"] * 3 or report["ok"]):
        raise RuntimeError("Unverified baseline")
    return verdict
