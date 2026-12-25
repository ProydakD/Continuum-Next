"""python -m experiments.continuum3_v5.adviser --help"""

import argparse
from collections import Counter
from contextlib import ExitStack
from hashlib import file_digest
from pathlib import Path

from .controllers import BRANCHES, load_choices
from .protocol import MODELS, canonical, parse, require
from .queue import Queue, open_sender
from .series import Study, read_worlds, requests, run


def checksum(path):
    with open(path, "rb") as source:
        return file_digest(source, "sha256").hexdigest()


def parser():
    cli = argparse.ArgumentParser(description="Только синтетические миры Transfer5; по умолчанию off.")
    sub = cli.add_subparsers(dest="action", required=True)
    for name in ("run", "prepare"):
        p = sub.add_parser(name)
        p.add_argument("--study", choices=BRANCHES, required=True)
        p.add_argument("--split", choices=("dev", "check", "final", "calibration"), required=True)
        p.add_argument("--series", required=True)
        p.add_argument("--repeat", type=int, default=0)
        p.add_argument("--worlds", type=Path, required=True)
        p.add_argument("--journal", type=Path)
        p.add_argument("--baseline")
        p.add_argument("--db", type=Path, required=name == "prepare")
        p.add_argument("--adviser", choices=MODELS, required=name == "prepare")
        if name == "prepare":
            p.add_argument("--adviser-mode", choices=("shadow",), required=True)
        else:
            p.add_argument("--adviser-mode", choices=("off", "shadow", "replay", "sandbox"), default="off")
            p.add_argument("--trace", type=Path)
            selection = p.add_mutually_exclusive_group()
            selection.add_argument("--select-threshold", type=Path)
            selection.add_argument("--frozen-threshold", type=Path)
    for name in ("audit", "status", "dry-run", "offline-recount", "live", "resume", "retry"):
        p = sub.add_parser(name)
        p.add_argument("--db", type=Path, required=True)
        if name in ("live", "resume"):
            p.add_argument("--network", action="store_true", required=True)
            p.add_argument("--coordinator", action="store_true", required=True)
            p.add_argument("--adviser-mode", choices=("shadow",), required=True)
            p.add_argument("--adviser", choices=MODELS, required=True)
            p.add_argument("--plan-sha256", required=True)
        if name == "retry":
            p.add_argument("--dispatch", required=True)
            p.add_argument("--coordinator", action="store_true", required=True)
    return cli


def main(args):
    with ExitStack() as stack:
        if args.action not in ("run", "prepare"):
            q = stack.enter_context(Queue(args.db, write=args.action in ("live", "resume", "retry")))
            if args.action in ("live", "resume"):
                q.drain(args.adviser, args.plan_sha256, open_sender(args.adviser))
            elif args.action == "retry":
                q.retry(args.dispatch)
            return q.recount()

        config = Study(args.study, args.split, args.series, args.repeat)
        require(args.series.strip() and args.repeat >= 0, "bad_series")
        require(not args.baseline or args.journal, "baseline_requires_journal")
        rows = read_worlds(args.worlds)
        journal = load_choices(args.study, args.journal, args.baseline) if args.journal else None
        meta = dict(provider=args.adviser, study=args.study, split=args.split, series=args.series,
                    repeat=args.repeat, worlds_sha256=checksum(args.worlds),
                    journal_sha256=checksum(args.journal) if args.journal else None,
                    baseline=(args.baseline or BRANCHES[args.study][1]) if args.journal else "local",
                    implementation={name: checksum(Path(__file__).with_name(name + ".py"))
                                    for name in ("series", "protocol", "controllers", "queue")})
        if args.action == "prepare":
            q = stack.enter_context(Queue(args.db, create=True))
            counts = Counter()
            result = q.prepare(meta, requests(config, rows, journal, args.adviser, counts))
            return dict(result, eligibility=counts)

        receipt = emit = None
        status = {}
        threshold = 0
        if args.adviser_mode != "off":
            require(args.adviser, "explicit_provider_required")
            if args.db is not None and args.db.is_file():
                q = stack.enter_context(Queue(args.db))
                status = q.recount()
                observed = set(status["models"]) - {"unknown"}
                require(len(observed) <= 1, "split_model_versions_before_scoring")
                recorded = status["meta"]
                if all(recorded[k] == value for k, value in meta.items()):
                    receipt = q.receipt
                else:
                    status = dict(reason="different_series")
            if args.trace:
                dest = stack.enter_context(args.trace.open("x", encoding="utf-8", newline="\n"))
                def emit(entry):
                    dest.write(canonical(entry) + "\n")
            if args.frozen_threshold:
                frozen = parse(args.frozen_threshold.read_text(encoding="utf-8"))
                require(frozen["split"] == "check" and frozen["provider"] == args.adviser
                        and frozen["study"] == args.study and frozen["baseline"] == meta["baseline"]
                        and frozen["implementation"] == meta["implementation"], "threshold_mismatch")
                threshold = frozen["selection"]["threshold"]
        report = run(config, rows, journal=journal, mode=args.adviser_mode, provider=args.adviser,
                     receipt=receipt, emit=emit, threshold=threshold, select_threshold=bool(args.select_threshold))
        if args.select_threshold:
            with args.select_threshold.open("x", encoding="utf-8", newline="\n") as dest:
                dest.write(canonical(dict(meta, plan_sha256=status["plan_sha256"],
                                          selection=report["selected_threshold"])) + "\n")
        if "estimated_usd" in status and status["started"]:
            cost = status["estimated_usd"]
            for key, n in (("step", "assigned"), ("proved", "native_proved")):
                denom = report["counts"].get(n)
                status["estimated_usd_per_" + key] = cost / denom if cost is not None and denom else None
                status["observed_ms_per_" + key] = status["observed_ms"] / denom if denom else None
        return dict(report, source=meta, ledger=status)


if __name__ == "__main__":
    try:
        print(canonical(main(parser().parse_args())))
    except (ValueError, KeyError, OSError) as exc:
        raise SystemExit(f"adviser: {exc}") from None
