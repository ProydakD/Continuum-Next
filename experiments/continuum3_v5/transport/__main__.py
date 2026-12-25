"""T5. prepare, dry-run, audit, append и пересчёт полностью автономны."""

import argparse
import json
import sqlite3
import sys
from contextlib import nullcontext
from pathlib import Path

from .protocol import calibration, canonical, decode
from .queue import Queue
from .wire import coordinator_sender


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)

    def command(name):
        p = commands.add_parser(name)
        p.add_argument("database", type=Path)
        return p

    prep = command("prepare")
    prep.add_argument("--rows", type=Path)
    prepare = prep.add_mutually_exclusive_group(required=True)
    prepare.add_argument("--plan", type=Path)
    prepare.add_argument("--calibration", action="store_true")
    prepare.add_argument("--vi-calibration", action="store_true")
    command("dry-run")
    command("audit").add_argument("--export", type=Path)
    command("status")
    command("manifest").add_argument("--export", type=Path, required=True)
    command("receipts").add_argument("--export", type=Path, required=True)
    append = command("append").add_mutually_exclusive_group(required=True)
    append.add_argument("--step", type=Path)
    append.add_argument("--vi-calibration", action="store_true")
    command("retry").add_argument("--dispatch", required=True)
    for name in ("live", "resume"):
        live = command(name)
        live.add_argument("--coordinator", required=True, action="store_true")
        live.add_argument("--workers", type=int, default=1)
    command("offline-recount").add_argument("--rates", type=Path)
    scenario = commands.add_parser("estimate")
    scenario.add_argument("scenarios", type=Path)
    scenario.add_argument("--rates", type=Path)
    args = parser.parse_args()
    action = args.action
    if action == "estimate":
        from .accounting import DEFAULT_RATES, estimate
        rates = decode(args.rates.read_bytes()) if args.rates else DEFAULT_RATES
        return list(estimate(decode(args.scenarios.read_bytes()), rates))
    with Queue(args.database, create=action == "prepare") as queue:
        if action == "prepare":
            plan = (decode(args.plan.read_bytes()) if args.plan
                    else calibration("VI" if args.vi_calibration else "III"))
            if args.rows:
                if not args.plan:
                    parser.error("--rows requires --plan")
                with args.rows.open("rb") as rows:
                    queue.prepare(plan, (decode(line) for line in rows))
            else:
                queue.prepare(plan)
            return queue.audit()
        if action == "dry-run":
            return queue.audit()
        if action == "audit":
            with args.export.open("xb") if args.export else nullcontext() as export:
                return queue.audit(export)
        if action == "append":
            added = (queue.append(decode(args.step.read_bytes())) if args.step
                     else queue.append_calibration())
            return dict(added=int(added), series=queue.metadata()["series"])
        if action == "receipts":
            with args.export.open("xb") as export:
                for record in queue.receipts():
                    export.write(canonical(record) + b"\n")
        if action == "manifest":
            with args.export.open("xb") as export:
                export.write(canonical(queue.metadata()) + b"\n")
            return dict(plan_sha256=queue.metadata()["plan_sha256"])
        if action == "retry":
            return dict(prepared=queue.retry(args.dispatch))
        if action == "offline-recount":
            from .accounting import recount
            if queue.metadata().get("schema_version") == 2:
                queue.audit()
            return recount(queue, decode(args.rates.read_bytes()) if args.rates else None)
        if action in ("live", "resume"):
            return queue.run(coordinator_sender(), workers=args.workers)
        return queue.status()


if __name__ == "__main__":
    try:
        print(json.dumps(cli(), ensure_ascii=False, sort_keys=True))
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        # Не печатать пути, фрагменты входов или HTTP-заголовки.
        reason = str(exc) if type(exc) is ValueError else type(exc).__name__
        print(f"T5: {reason}", file=sys.stderr)
        sys.exit(2)
