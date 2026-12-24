"""Локальная диагностика R3. Не открывает пользовательскую БД или сетевое соединение."""
import argparse
import json
from pathlib import Path

from . import advise, batch, series


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("advise", "batch"):
        commands.add_parser(action).add_argument("input", type=Path)
    commands.add_parser("reader")
    commands.add_parser("graphs")
    prepare = commands.add_parser("preflight")
    prepare.add_argument("root", type=Path)
    prepare.add_argument("--pilot", action="store_true")
    commands.add_parser("run").add_argument("directory", type=Path)
    judge = commands.add_parser("truth")
    judge.add_argument("directory", type=Path)
    judge.add_argument("target", type=Path)
    score = commands.add_parser("report")
    score.add_argument("directory", type=Path)
    score.add_argument("--truth", type=Path, required=True)
    score.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.action == "reader":
        return series.reader_process()
    if args.action == "preflight":
        return series.preflight(args.root, pilot=args.pilot)
    if args.action == "run":
        return series.run(args.directory)
    if args.action == "truth":
        return series.write_truth(args.directory, args.target)
    if args.action == "report":
        from .report import report

        return report(args.directory, args.truth, args.out or args.directory)
    if args.action == "graphs":
        from .graphs import compare, store_check

        result = dict(exhaustive=compare(), store=store_check())
    else:
        value = json.loads(args.input.read_bytes())
        result = batch(value) if args.action == "batch" else advise(**value)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
