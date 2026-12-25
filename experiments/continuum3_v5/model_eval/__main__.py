"""Transfer5 / III: формирование планов без сети; отдельная локальная оценка."""

import argparse
from pathlib import Path

from .forms import compact
from .plans import tune


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("tune", "check", "final", "dev"):
        build = commands.add_parser(name)
        build.add_argument("source", type=Path)
        build.add_argument("out", type=Path)
        if name != "tune":
            build.add_argument("selection", type=Path)
    for name in ("choose", "score"):
        grade = commands.add_parser(name)
        grade.add_argument("plan_dir", type=Path)
        grade.add_argument("receipts", type=Path)
        grade.add_argument("out", type=Path)
        grade.add_argument("--source", type=Path, required=True)
        grade.add_argument("--certificates", type=Path, required=True)
        if name == "score":
            grade.add_argument("--tune-dir", type=Path)
            grade.add_argument("--tune-receipts", type=Path)
    args = parser.parse_args()
    if args.action == "tune":
        result = tune(args.source, args.out)
    elif args.action in ("choose", "score"):
        from .scoring import evaluate
        result = evaluate(args)
    else:
        from .branches import build_plan
        result = build_plan(args.source, args.out, args.action, args.selection)
    print(compact(result))


if __name__ == "__main__":
    main()
