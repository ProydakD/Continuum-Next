"""Отдельная, всегда закрытая очередь Transfer6. Тела и локальные карты не копируем."""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from . import digest, encode, sha256
from .pricing import forecast


REGISTRATION = "continuum.transfer/6:offline-dev-check-v1"
ASTRA = {"provider": "openai", "model": "gpt-6.3-astra", "effort": "xhigh",
         "store": False, "truncation": "disabled"}
PROFILES = {
    ("IV", "primary"): ASTRA,
    ("IV", "replication"): {**ASTRA, "model": "gpt-6.2-sol"},
    ("VI", "decisions"): {"provider": "openai", "model": "gpt-6-luna",
                          "endpoint": "/v1/decisions"},
    ("VI", "astra"): ASTRA,
}
LABELS = {"series", "project", "case", "arm", "role", "schema", "policy"}
HASHES = {"snapshot_sha256", "mapping_sha256"}
FIELDS = LABELS | HASHES | {"round", "repeat"}
INPUT_HASHES = {"visible_sha256", "packet_sha256", "variants_sha256"}
ASSIGNMENT_FIELDS = FIELDS | INPUT_HASHES | {
    "assignment_id", "state", "owner", "frozen_utc", "profile", "registration", "visible_bytes",
}


def utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_lines(raw: bytes) -> list[dict]:
    result = []
    for line in raw.splitlines(keepends=True):
        row = json.loads(line.decode("utf-8"))
        if not isinstance(row, dict) or encode(row) + b"\n" != line:
            raise ValueError("noncanonical JSONL")
        result.append(row)
    return result


def lines(rows: list[dict]) -> bytes:
    return b"".join(encode(r) + b"\n" for r in rows)


def _validate(row: dict) -> None:
    if any(not isinstance(row[k], str) or not row[k].strip() for k in LABELS):
        raise ValueError("invalid label")
    if (row["series"], row["role"]) not in PROFILES:
        raise ValueError("unsupported profile")
    if (type(row["round"]) is not int or row["round"] < 1
            or type(row["repeat"]) is not int or row["repeat"] < 0):
        raise ValueError("invalid round or repeat")
    if any(not re.fullmatch("[a-f0-9]{64}", row[k]) for k in HASHES):
        raise ValueError("invalid local digest")


def assignment(source: dict, timestamp: str) -> dict:
    if set(source) != FIELDS | {"visible", "variants"}:
        raise ValueError("unexpected source fields")
    _validate(source)
    packet = {k: source[k] for k in ("visible", "variants")}
    visible, variants = packet["visible"], packet["variants"]
    if (not isinstance(visible, dict) or not visible or not isinstance(variants, list)
            or not variants or (source["series"] == "VI" and len(set(map(digest, variants))) < 2)):
        raise ValueError("missing input or insufficient variants")
    row = {k: source[k] for k in FIELDS}
    row.update(profile=PROFILES[row["series"], row["role"]], registration=REGISTRATION,
               visible_sha256=digest(visible), variants_sha256=digest(variants),
               packet_sha256=digest(packet), visible_bytes=len(encode(visible)))
    return dict(row, assignment_id=digest(row), state="owner_hold", owner="coordinator",
                frozen_utc=timestamp)


def _validate_pairs(rows: list[dict], timestamp: str) -> None:
    pairs = {}
    for row in rows:
        if (set(row) != ASSIGNMENT_FIELDS or type(row["visible_bytes"]) is not int
                or row["visible_bytes"] <= 0
                or any(not re.fullmatch("[a-f0-9]{64}", row[k]) for k in INPUT_HASHES)):
            raise ValueError("invalid assignment fields")
        _validate(row)
        core = {k: v for k, v in row.items()
                if k not in {"assignment_id", "state", "owner", "frozen_utc"}}
        series, role = row["series"], row["role"]
        if (row["state"] != "owner_hold" or row["owner"] != "coordinator"
                or row["frozen_utc"] != timestamp or row["registration"] != REGISTRATION
                or row["assignment_id"] != digest(core)
                or encode(row["profile"]) != encode(PROFILES[series, role])):
            raise ValueError("unbound assignment")
        key = (series, row["project"], row["case"], row["repeat"], row["round"],
               row["arm"] if series == "IV" else None)
        pair = pairs.setdefault(key, {})
        if role in pair:
            raise ValueError("duplicate logical assignment")
        pair[role] = row["packet_sha256"], row["snapshot_sha256"], row["mapping_sha256"]
    for pair in pairs.values():
        if len(pair) != 2 or len(set(pair.values())) != 1:
            raise ValueError("missing role or divergent initial packet")


def _bundle(rows: list[dict], sources: list[dict], timestamp: str) -> dict[str, bytes]:
    if datetime.fromisoformat(timestamp).tzinfo != timezone.utc:
        raise ValueError("missing UTC time")
    if (not sources or any(set(s) != {"count", "sha256"} or type(s["count"]) is not int
                           or s["count"] < 0 or not re.fullmatch("[a-f0-9]{64}", s["sha256"])
                           for s in sources) or sum(s["count"] for s in sources) != len(rows)):
        raise ValueError("invalid source list")
    _validate_pairs(rows, timestamp)
    files = {"assignments.jsonl": lines(rows)}
    parts = {}
    for (series, role), profile in PROFILES.items():
        selected = [r for r in rows if (r["series"], r["role"]) == (series, role)]
        name = f"{series}-{role}.jsonl"
        files[name] = lines(selected)
        parts[name] = {"series": series, "role": role, "profile": profile,
                       "queue_sha256": sha256(files[name]), "forecast": forecast(selected)}
    manifest = {
        "registration": REGISTRATION, "frozen_utc": timestamp, "owner": "coordinator",
        "state": "owner_hold", "provider_compatibility": "unverified",
        "ceiling_usd_all_series": 10, "authorized": False, "external_requests": 0,
        "assignments": len(rows), "sources": sources, "parts": parts,
        "assignments_sha256": sha256(files["assignments.jsonl"]),
    }
    files["manifest.json"] = encode(manifest) + b"\n"
    return files


def _read_inputs(paths: list[Path], timestamp: str) -> tuple[list[dict], list[dict]]:
    rows, sources = [], []
    for path in paths:
        raw = path.read_bytes()
        batch = parse_lines(raw)
        rows.extend(assignment(row, timestamp) for row in batch)
        sources.append({"sha256": sha256(raw), "count": len(batch)})
    return rows, sources


def freeze(out: Path, inputs: list[Path]) -> dict:
    timestamp = utc()
    files = _bundle(*_read_inputs(inputs, timestamp), timestamp)
    out.mkdir(parents=True, exist_ok=False)
    # Манифест пишем последним: неполная запись не является готовой очередью.
    for name, raw in files.items():
        with (out / name).open("xb") as target:
            target.write(raw)
    return verify(out, sha256(files["manifest.json"]), inputs)


def verify(out: Path, expected: str | None = None, inputs: list[Path] | None = None) -> dict:
    raw = (out / "manifest.json").read_bytes()
    if expected is not None and sha256(raw) != expected:
        raise ValueError("wrong manifest digest")
    manifest = json.loads(raw.decode("utf-8"))
    timestamp = manifest["frozen_utc"]
    if inputs:
        rows, sources = _read_inputs(inputs, timestamp)
    else:
        rows = parse_lines((out / "assignments.jsonl").read_bytes())
        sources = manifest["sources"]
    files = _bundle(rows, sources, timestamp)
    if set(files) != {p.name for p in out.iterdir()}:
        raise ValueError("unexpected or absent part")
    if any((out / k).is_symlink() or (out / k).read_bytes() != v for k, v in files.items()):
        raise ValueError("changed manifest or queue part")
    return {"manifest_sha256": sha256(raw), "assignments": len(rows), "state": "owner_hold",
            "source_check": bool(inputs), "expected_check": expected is not None}
