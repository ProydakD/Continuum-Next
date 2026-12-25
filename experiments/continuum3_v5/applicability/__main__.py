"""Использование: python -m experiments.continuum3_v5.applicability --help."""

from argparse import ArgumentParser
from pathlib import Path
import json


def main():
    parser = ArgumentParser()
    parser.add_argument("command", choices=["assign", "run", "score"])
    parser.add_argument("worlds", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--split", choices=["dev", "check", "final"])
    parser.add_argument("--freeze", type=Path, help="check/freeze.json для назначения final")
    parser.add_argument("--tables", type=Path, help="новое место для отдельного пересчёта")
    args = parser.parse_args()
    if args.command == "assign":
        from .protocol import assign
        if not args.split or args.tables:
            parser.error("assign требует --split без --tables")
        result = assign(args.worlds, args.out, args.split, args.freeze)
    elif args.split or args.freeze:
        parser.error("--split и --freeze указывают только при назначении")
    elif args.command == "run":
        from .run import run
        if args.tables:
            parser.error("--tables только при пересчёте")
        result = run(args.worlds, args.out)
    else:
        from .score import score
        result = score(args.worlds, args.out, args.tables or args.out / "tables")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
