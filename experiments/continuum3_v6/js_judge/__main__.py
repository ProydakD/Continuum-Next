"""Локальная диагностика IV/1. Публичный режим не открывает закрытые проверки."""

import argparse
import json
from pathlib import Path

from . import block
from .judge import calibrate, control_block, freeze, now, validate_freeze, write
from .sandbox import FLAGS, IMAGE, digest
from .visible import load_cases


def run(args):
    cases = load_cases(args.index)
    submissions = None
    if args.sessions:
        submissions = block.verify(args.sessions, args.seal_sha256, cases)

    args.out.mkdir(exist_ok=False, parents=True)
    if args.mode == "public":
        if submissions and any(row["status"] != "no_submission" for row in submissions):
            raise ValueError("not a paused block")
        # Все тесты здесь видимые, в том числе при повторе из чистой поставки.
        controls = control_block(args.out, cases, {case: {"tests": []} for case in cases})
        results = [r for (r,) in controls.values()]
        isolated = sum("values" in row["measurement"] for row in results)
        failures = sum(not row["visible_pass"] for row in results)
        return {
            "utc": now(), "image": IMAGE, "docker_flags": FLAGS, "cases": len(cases),
            "index_sha256": digest((args.index / "index.json").read_bytes()),
            "visible_baseline_fail": failures, "isolated_successful_exits": isolated,
            "ok": isolated == failures == len(cases), "seal_sha256": args.seal_sha256,
            "sealed_no_submission": len(submissions) if submissions else None,
            "model_score": None, "model_calls": 0,
        }

    plan = json.loads(args.plan.read_bytes())
    if args.mode == "freeze":
        return freeze(args.out, cases, plan)
    frozen = validate_freeze(cases, plan, args.frozen, args.frozen_sha256)
    if args.mode == "calibrate":
        return calibrate(args.out, cases, plan, frozen, args.references)
    if not submissions or not any(row["status"] == "submitted" for row in submissions):
        raise ValueError("no local submissions; use public for an unstarted series")
    return block.adjudicate(args.out, submissions, cases, plan, frozen)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--index", required=True, type=Path, help="directory with IV/1 index.json")
    parser.add_argument("--mode", choices=("public", "freeze", "calibrate", "replay"), default="public")
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--references", type=Path)
    parser.add_argument("--frozen", type=Path)
    parser.add_argument("--frozen-sha256")
    parser.add_argument("--sessions", type=Path)
    parser.add_argument("--seal-sha256")
    args = parser.parse_args()
    if args.mode != "public" and not args.plan:
        parser.error("private plan required")
    if args.mode in ("calibrate", "replay") and not (args.frozen and args.frozen_sha256):
        parser.error("signed frozen.json required")
    if args.mode == "calibrate" and not args.references:
        parser.error("reference export required")
    if bool(args.sessions) != bool(args.seal_sha256) or (args.mode == "replay" and not args.sessions):
        parser.error("session block and pinned seal required")
    result = run(args)
    write(args.out / "summary.json", result)
    print(json.dumps(result, sort_keys=True))
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
