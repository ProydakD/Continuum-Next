"""Парная диагностика транспорта на уже известных задачах, не независимая оценка качества."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

from continuum_next.compact import compact_context, expand_context
from continuum_next.ledger import canonical
from . import field, field_readers, pilot
from .relay_v2 import live_key


BASE = Path("artifacts/field-readers-01")


def pairs():
    original = field_readers.audit(BASE)
    field.check(original["mode"] == "live" and not original["errors"], "expected complete reference")
    trials = [json.loads(row) for row in (BASE / "trials.jsonl").read_bytes().splitlines()]
    for (case, arm, body), trial in zip(field_readers.schedule(field_readers.protocol(True)), trials, strict=True):
        if arm != "next":
            continue
        payload = json.loads(body["input"])
        packed = compact_context(payload["handoff"])
        field.check(expand_context(json.loads(canonical(packed))) == payload["handoff"], "lossy context")
        query = canonical({**payload, "handoff": packed})
        yield case, {**body, "input": query}, trial


def protocol():
    return {"field_readers": field.digest(BASE / "summary.json"), "mode": "live",
            "code": field.digest(Path(__file__)), "codec": field.digest(Path("continuum_next/compact.py")),
            "primary": "same three questions and exact answers; change only handoff, measure input tokens",
            "stop": "first technical error, no retries", "max_calls": 3,
            "cases": [case["name"] for case, _, _ in pairs()]}


def run(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=False)
    pilot.write_json(folder / "plan.json", protocol())
    key = live_key()
    with (folder / "trials.jsonl").open("x", encoding="utf-8", newline="\n") as log:
        for case, body, _ in pairs():
            trial = {"case": case["name"], "request": body}
            start = time.monotonic()
            try:
                trial["answer"] = pilot.ask(body, key, trial)
            except pilot.PilotError as error:
                trial["error"] = str(error)
            trial["ms"] = round((time.monotonic() - start) * 1000)
            log.write(canonical(trial) + "\n")
            log.flush()
            if "error" in trial:
                break
    pilot.write_json(folder / "summary.json", recount(folder))


def recount(folder: Path) -> dict:
    field.check(field.read(folder / "plan.json") == protocol(), "plan mismatch")
    trials = [json.loads(row) for row in (folder / "trials.jsonl").read_bytes().splitlines()]
    exact = errors = previous = 0
    for i, (case, body, reference) in enumerate(pairs()):
        previous += reference["input_tokens"]
        if i >= len(trials):
            continue
        trial = trials[i]
        field.check(trial["request"] == body and trial["case"] == case["name"], "pair mismatch")
        if "error" in trial:
            field.check(i == len(trials) - 1, "unexpected retry")
            errors += 1
        else:
            field.check(trial["model"] == reference["model"] and 0 < trial["output_tokens"] <= 1000
                        and trial["input_tokens"] > 0, "transport mismatch")
            exact += canonical(trial["answer"]) == canonical(case["expected"])
    field.check(0 < len(trials) <= 3 and (errors or len(trials) == 3), "missing trials")
    return {"mode": "live", "model_calls": len(trials), "errors": errors, "exact": exact,
            "original_input_tokens": previous, "unknown_usage": sum("input_tokens" not in t for t in trials),
            "trials_sha256": field.digest(folder / "trials.jsonl"),
            **{k: sum(t.get(k, 0) for t in trials) for k in ("input_tokens", "output_tokens", "ms")}}


def audit(folder: Path) -> dict:
    result = recount(folder)
    field.check(field.read(folder / "summary.json") == result, "incorrect summary")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--audit", type=Path)
    mode.add_argument("--live", type=Path, help="новая папка; три платных вызова, не повторять автоматически")
    args = parser.parse_args()
    if args.live:
        run(args.live)
    result = audit(args.live or args.audit)
    print(canonical(result))
    raise SystemExit(1 if result["errors"] else 0)
