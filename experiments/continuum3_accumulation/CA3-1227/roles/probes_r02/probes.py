"""Read-only dispatcher for supplemental Prettier formatting exercises."""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
VAULT = LAB / "private" / "probes_r02"
BRIDGE = HERE.parent / "bridge_r02"
sys.path.insert(0, str(BRIDGE))
import bridge

if Path(bridge.__file__).resolve().parent != BRIDGE:
    raise RuntimeError("Prettier probes require a separate Python process")

DIGEST = re.compile("[0-9a-f]{64}")
ATTEMPTS = 3


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def encode(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def fingerprint(files) -> str:
    return sha(encode({name: sha(raw) for name, raw in files.items()}))


def engine() -> dict:
    paths = (HERE / "probes.py", BRIDGE / "bridge.py", BRIDGE / "driver.cjs",
             HERE.parent / "field_r02" / "call.cjs", HERE.parent / "field_r02" / "sandbox.cjs")
    return {path.name: sha(path.read_bytes()) for path in paths}


def contract(description: dict) -> dict:
    return {k: v for k, v in description.items() if k not in ("task", "judge", "origin")}


def judge_hash(card: dict) -> str:
    return sha(encode({k: card[k] for k in ("engine", "contract", "visible", "checks")}))


def _registry():
    ref = (HERE / "ACTIVE").read_text("ascii").strip()
    if not DIGEST.fullmatch(ref):
        raise bridge.InfrastructureError("invalid probe registry pointer")
    raw = (VAULT / "bindings" / f"{ref}.json").read_bytes()
    if sha(raw) != ref:
        raise bridge.InfrastructureError("probe registry changed")
    return json.loads(raw)


def keys() -> list[str]:
    return [card["key"] for card in _registry()["cards"]]


def _lookup(key):
    for card in _registry()["cards"]:
        if card["key"] == key:
            if card["engine"] != engine() or card["judge"] != judge_hash(card):
                raise bridge.InfrastructureError("probe runtime changed; rebind before use")
            original = bridge.describe(card["base_key"])
            if sha(encode(contract(original))) != card["contract"]:
                raise bridge.InfrastructureError("probe base metadata drift")
            return card, original
    raise KeyError("unknown probe")


def _visible(card):
    files = bridge.visible(card["base_key"])
    if fingerprint(files) != card["visible"]:
        raise bridge.InfrastructureError("probe base source drift")
    return files


def describe(key: str) -> dict:
    card, original = _lookup(key)
    return original | {field: card[field] for field in ("task", "judge", "origin")}


def visible(key: str) -> dict[str, bytes]:
    card, _ = _lookup(key)
    return _visible(card)


def public(key: str, edits: dict[str, bytes], extra: str = "") -> dict:
    card, _ = _lookup(key)
    _visible(card)
    return bridge.public(card["base_key"], edits, extra)


def _assess(card, attempts):
    checks = card["checks"]
    if len(attempts) != ATTEMPTS:
        raise bridge.InfrastructureError("incomplete trial series")
    evidence = dict(total=len(checks), attempts=len(attempts), observations_sha256=sha(encode(attempts)))
    first = attempts[0]
    if not all(attempt == first for attempt in attempts):
        reason = "unstable"
    elif not isinstance(first, list) or len(first) != len(checks):
        reason = "program_error"
    else:
        failed = [i for i, (actual, check) in enumerate(zip(first, checks, strict=True))
                  if actual != {"first": check["sha"], "second": check["sha"]}]
        evidence["failed"] = len(failed)
        evidence["mismatch"] = failed
        reason = "format_or_repeat_mismatch" if failed else "passed"
    return dict(success=int(reason == "passed"), reason=reason, evidence=evidence)


def _run(card, edits):
    _visible(card)
    inputs = [{k: case[k] for k in ("input", "options")} for case in card["checks"]]
    attempts = bridge.observe(card["base_key"], edits, inputs, attempts=ATTEMPTS)
    return _assess(card, attempts), attempts


def judge(key: str, edits: dict[str, bytes]) -> dict:
    card, _ = _lookup(key)
    result, _ = _run(card, edits)
    return result
