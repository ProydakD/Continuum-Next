"""Приёмка закрытых проб ESLint. Движок и видимость поставляет bridge_p05."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
PRIVATE = LAB / "private/probes_p05"
BRIDGE = HERE.parent / "bridge_p05"

sys.path.insert(0, str(BRIDGE))
import bridge  # noqa: E402

if Path(bridge.__file__).resolve().parent != BRIDGE:
    raise RuntimeError("Run each project in its own Python process")


def encode(obj) -> bytes:
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode()


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def source_digest() -> str:
    return sha(Path(__file__).read_bytes())


def package_digest(spec: dict) -> str:
    return sha(encode({
        "cases": spec["cases"],
        "verification": source_digest(),
        "bridge": spec["engine"],
        "environment": spec["environment"],
        "snapshot": spec["visible"],
    }))


def index() -> dict:
    version = (HERE / "ACTIVE").read_text(encoding="utf-8").strip()
    if not version.isalnum():
        raise ValueError("Invalid probe inventory pointer")
    return read_version(version)


def read_version(version: str) -> dict:
    material = (PRIVATE / version / "catalog.json").read_bytes()
    if sha(material) != (HERE / version / "catalog.sha256").read_text(encoding="utf-8").strip():
        raise RuntimeError("Inventory digest mismatch")
    return json.loads(material)


def _check(spec: dict) -> None:
    if spec["judge"] != package_digest(spec):
        raise RuntimeError("Unregistered witness set")
    for filename, digest in spec["engine"].items():
        if sha((BRIDGE / filename).read_bytes()) != digest:
            raise RuntimeError("Bridge changed. Run a fresh binding and proof")


def keys() -> list[str]:
    return [s["key"] for s in sorted(index().values(), key=lambda s: (s["step"], s["slot"]))]


def visible_hash(files: dict[str, bytes]) -> str:
    return sha(encode({name: sha(raw) for name, raw in files.items()}))


def visible(key: str) -> dict[str, bytes]:
    spec = index()[key]
    _check(spec)
    describe(key)
    files = bridge.visible(spec["base_key"])
    if visible_hash(files) != spec["visible"]:
        raise RuntimeError("Different visible input")
    return files


def describe(key: str) -> dict:
    spec = index()[key]
    _check(spec)
    base = dict(bridge.describe(spec["base_key"]))
    if sha(encode({k: v for k, v in base.items() if k not in ("task", "judge", "origin")})) != spec["context"]:
        raise RuntimeError("Different base manifest")
    base.update(task=spec["task"], judge=spec["judge"], origin=spec["origin"])
    return base


def public(key: str, edits: dict[str, bytes], extra: str = "") -> dict:
    spec = index()[key]
    visible(key)
    return bridge.public(spec["base_key"], edits, extra)


def _observe(case, diagnostics):
    if any(d.get("fatal") or d.get("ruleId") != case["input"]["rule"] or
           d.get("severity") != 2 or not d.get("message") or
           "Definition for rule" in d["message"] for d in diagnostics):
        return "invalid"
    if "positions" not in case:
        return len(diagnostics)
    if any(d.get("fix") for d in diagnostics):
        return "unexpected-fix"
    return sorted([[d["line"], d["column"]] for d in diagnostics])


def evaluate(spec: dict, edits: dict[str, bytes]) -> dict:
    _check(spec)
    cases = spec["cases"]
    try:
        replies = bridge.verify_cases(spec["base_key"], edits, [x["input"] for x in cases])
    except bridge.CandidateError:
        return dict(success=0, reason="candidate-error", evidence={"judge": spec["judge"]})
    return assess(spec, replies)


def assess(spec, replies):
    cases = spec["cases"]
    if len(replies) != len(cases):
        raise RuntimeError("Incomplete verification output")
    observations = [_observe(case, actual) for case, actual in zip(cases, replies, strict=True)]
    failures = [i for i, (case, seen) in enumerate(zip(cases, observations, strict=True))
                if seen != case.get("positions", case.get("count"))]
    return dict(success=int(not failures), reason="pass" if not failures else "diagnostics",
                evidence=dict(judge=spec["judge"], failed=failures, cases=len(cases), observed=observations,
                              digest=sha(encode(replies))))


def judge(key: str, edits: dict[str, bytes]) -> dict:
    spec = index()[key]
    visible(key)
    return evaluate(spec, edits)
