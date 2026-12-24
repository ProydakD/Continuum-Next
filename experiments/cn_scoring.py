"""Независимая проверка полноты и пересчёт CN Next 01. Не импортирует продукт и стенд."""
from __future__ import annotations

import argparse
import gzip
import json
import math
import re
from hashlib import sha256
from pathlib import Path

from .cn_scoring_metrics import summarize

PLAN = Path(__file__).resolve().parents[1] / "artifacts" / "cn-next-01" / "plan.json"
PLAN_SHA256 = "3f9e9291e57735114f76e168e2321a1a2152018440e90a1902a2bc066856f5bd"
HEX = re.compile("[0-9a-f]{64}")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _object(pairs):
    obj = {}
    for key, value in pairs:
        _require(key not in obj, f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def _finite(value):
    number = float(value)
    _require(math.isfinite(number), "non-finite JSON number")
    return number


def _parse(raw):
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_object,
                     parse_constant=_finite, parse_float=_finite)
    _require(isinstance(obj, dict), "expected JSON object")
    return obj


def _lines(raw, name):
    for line, value in enumerate(raw.splitlines(), 1):
        try:
            yield _parse(value)
        except ValueError as exc:
            raise ValueError(f"{name}:{line}: {exc}") from exc


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _ids(values, key, *, empty=False):
    _require(isinstance(values, list) and (empty or values) and all(map(_text, values)), key)
    _require(len(values) == len(set(values)), f"duplicate {key}")
    return set(values)


def _manifest(m):
    _require(m.get("schema") == "cn.series/1", "unknown manifest schema")
    _require(m.get("plan_sha256") == PLAN_SHA256, "plan mismatch")
    _require(_text(m.get("inputs_sha256")) and HEX.fullmatch(m["inputs_sha256"]), "inputs_sha256")
    _require(_text(m.get("series")) and _text(m.get("mode")), "series or mode")
    _require(type(m.get("level")) is int and m["level"] in range(1, 5), "level")
    _require(type(m.get("seed")) is int, "seed")
    for key in ("model", "effort"):
        _require(key in m and (_text(m[key]) or (m["level"] == 1 and m[key] is None)), key)
    _require(isinstance(m.get("limits"), dict) and m["limits"], "limits")
    for key in ("steps", "repeats"):
        _require(type(m.get(key)) is int and m[key] >= 1, key)
    for key in ("arms", "unavailable"):
        _require(isinstance(m.get(key), dict) and all(_text(k) and _text(v) for k, v in m[key].items()), key)
    _require(m["arms"] and not m["arms"].keys() & m["unavailable"].keys(), "missing or excluded arms")
    if "candidate" in m:
        _require(_text(m["candidate"]) and m["candidate"] in m["arms"], "candidate")
    projects = _ids(m.get("projects"), "projects")
    if "project_clusters" in m:
        groups = m["project_clusters"]
        _require(isinstance(groups, dict) and groups.keys() == projects and all(map(_text, groups.values())),
                 "project_clusters must cover every project")
    return len(projects) * m["steps"] * m["repeats"] * len(m["arms"])


def _task(record, projects, steps):
    _require(isinstance(record, dict), "expected object")
    _require(_text(record.get("project")) and record["project"] in projects, "unknown project")
    _require(type(record.get("step")) is int and 1 <= record["step"] <= steps, "step out of range")
    return record["project"], record["step"]


def _truth(records, projects, steps):
    answers = {}
    for item in records:
        key = _task(item, projects, steps)
        _require(key not in answers, f"duplicate truth: {key}")
        correct = _ids(item.get("correct"), "correct")
        stale = _ids(item.get("stale"), "stale", empty=True)
        _require(not correct & stale, f"contradictory truth: {key}")
        _require(type(item.get("refusal")) is bool, "refusal")
        if "edges" in item:
            _ids(item["edges"], "edges", empty=True)
        answers[key] = item
    _require(len(answers) == len(projects) * steps, "incomplete truth")
    _require(len({"edges" in item for item in answers.values()}) == 1, "partial edge truth")
    return answers


def _observation(row, has_edges):
    _require(row.get("status") in ("ok", "timeout", "error") and _text(row.get("reason")), "status or reason")
    for key in ("first", "filtered", "final"):
        _require(key in row and (row[key] is None or _text(row[key])), key)
    _require(type(row.get("repeats_unjustified")) is int and row["repeats_unjustified"] >= 0,
             "repeats_unjustified")
    for key in ("tokens_in", "tokens_out", "elapsed_ms", "wait_ms", "usd"):
        _require(key in row, f"missing {key}; use null for unknown")
    for key in ("tokens_in", "tokens_out", "manual_edits", "storage_bytes"):
        value = row.get(key)
        _require(value is None or (type(value) is int and value >= 0), key)
    for key in ("elapsed_ms", "wait_ms", "usd", "human_minutes", "update_ms"):
        value = row.get(key)
        _require(value is None or (type(value) in (float, int) and math.isfinite(value) and value >= 0), key)
    if row["elapsed_ms"] is not None and row["wait_ms"] is not None:
        _require(row["wait_ms"] <= row["elapsed_ms"], "wait exceeds elapsed")
    _require(("edges" in row) == has_edges, "incompatible edges")
    if has_edges:
        _ids(row["edges"], "edges", empty=True)


def _trials(rows, m, digest, truth):
    indexed = {}
    projects = set(m["projects"])
    for row in rows:
        task = _task(row, projects, m["steps"])
        _require(row.get("series") == m["series"] and row.get("manifest_sha256") == digest, "manifest mismatch")
        _require(_text(row.get("arm")) and row["arm"] in m["arms"], "unassigned arm")
        _require(type(row.get("repeat")) is int and 1 <= row["repeat"] <= m["repeats"], "repeat out of range")
        key = (*task, row["repeat"], row["arm"])
        _require(key not in indexed, f"duplicate trial: {key}")
        for field in ("level", "mode", "model", "effort", "inputs_sha256", "plan_sha256", "limits", "seed"):
            if field in row:
                _require(type(row[field]) is type(m[field]) and row[field] == m[field], f"{field} drift: {key}")
        if "adapter_version" in row:
            _require(row["adapter_version"] == m["arms"][row["arm"]], f"adapter drift: {key}")
        _observation(row, "edges" in truth[task])
        indexed[key] = row
    return indexed


def _serialize(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def score(manifest, rows, truth, *, manifest_sha256=None):
    """Проверить все назначения. Для JSON с иным форматированием передать SHA-256 исходных байтов."""
    raw = PLAN.read_bytes()
    _require(sha256(raw).hexdigest() == PLAN_SHA256, "frozen plan changed")
    plan = _parse(raw)
    size = _manifest(manifest)
    _require(size <= plan["limits"]["local"]["max_assignments"], "assignment cap exceeded")
    digest = manifest_sha256 if manifest_sha256 is not None else sha256(_serialize(manifest)).hexdigest()
    _require(_text(digest) and HEX.fullmatch(digest), "manifest_sha256")
    answers = _truth(truth, set(manifest["projects"]), manifest["steps"])
    trials = _trials(rows, manifest, digest, answers)
    # Каждый ключ уникален и принадлежит допустимому произведению; равенство мощностей доказывает полноту.
    _require(len(trials) == size, f"incomplete series: {len(trials)} of {size}")
    result = summarize(manifest, trials, answers, plan)
    for name in ("metrics", "costs"):
        result[name].update(schema="cn.scoring/1", series=manifest["series"], plan_sha256=PLAN_SHA256,
                            manifest_sha256=digest, level=manifest["level"], mode=manifest["mode"])
    return result


def evaluate(directory: Path, truth: Path, *, manifest_sha256=None, truth_sha256=None):
    raw = (directory / "manifest.json").read_bytes()
    digest = sha256(raw).hexdigest()
    _require(manifest_sha256 is None or manifest_sha256 == digest, "unexpected manifest digest")
    answers = truth.read_bytes()
    answers_hash = sha256(answers).hexdigest()
    _require(truth_sha256 is None or truth_sha256 == answers_hash, "unexpected truth digest")
    paths = [p for p in (directory / "trials.jsonl", directory / "trials.jsonl.gz") if p.is_file()]
    _require(len(paths) == 1, "expected exactly one trials.jsonl or trials.jsonl.gz")
    trials = paths[0].read_bytes()
    trial_rows = _lines(gzip.decompress(trials) if paths[0].suffix == ".gz" else trials, "trials")
    answer_rows = _lines(gzip.decompress(answers) if truth.suffix == ".gz" else answers, "truth")
    result = score(_parse(raw), trial_rows, answer_rows, manifest_sha256=digest)
    for name in ("metrics", "costs"):
        result[name].update(truth_sha256=answers_hash, trials_sha256=sha256(trials).hexdigest())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--truth", required=True, type=Path)
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--truth-sha256")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--gzip", action="store_true", help="сжать pairs.jsonl (воспроизводимый gzip)")
    args = parser.parse_args()
    try:
        result = evaluate(args.directory, args.truth, manifest_sha256=args.manifest_sha256,
                          truth_sha256=args.truth_sha256)
        out = args.out or args.directory
        out.mkdir(parents=True, exist_ok=True)
        for name in ("metrics", "costs"):
            (out / f"{name}.json").write_bytes(_serialize(result[name]))
        pairs = (json.dumps(pair, ensure_ascii=False, allow_nan=False).encode() + b"\n" for pair in result["pairs"])
        if args.gzip:
            with gzip.GzipFile(out / "pairs.jsonl.gz", "wb", mtime=0) as compressed:
                compressed.writelines(pairs)
        else:
            with (out / "pairs.jsonl").open("wb") as stream:
                stream.writelines(pairs)
    except (ValueError, OSError, EOFError, OverflowError) as exc:
        parser.error(str(exc))
    metrics = result["metrics"]
    print(f"{metrics['series']}: {metrics['assigned']} assignments, {len(result['pairs'])} pairs -> {out}")


if __name__ == "__main__":
    main()
