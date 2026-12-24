"""План, запуск и автономный пересчёт P4."""

import argparse
from pathlib import Path

from .protocol import register
from .replay import replay
from .scoring import recount


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("plan", "run", "recount"):
        command = commands.add_parser(action)
        if action != "recount":
            command.add_argument("inputs", type=Path)
        command.add_argument("out", type=Path)
        if action == "plan":
            command.add_argument("--candidate", required=True)
    args = parser.parse_args()
    if args.action == "plan":
        register(args.inputs, args.out, args.candidate)
        return
    metrics = recount(args.out) if args.action == "recount" else replay(args.inputs, args.out)
    print("P4:", metrics["pairs"], "delta_pp:", metrics["delta_pp"])
    raise SystemExit(0 if metrics["complete"] else 2)


if __name__ == "__main__":
    main()
