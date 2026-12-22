"""Один автономный запуск или повторная проверка архивного результата."""
from argparse import ArgumentParser
from pathlib import Path

from ..codec import load, save, wire
from . import audit, project, run


def main():
    parser = ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    live = commands.add_parser("run")
    live.add_argument("archive", type=Path)
    live.add_argument("--seed", type=int, required=True)
    live.add_argument("--transfer", action="store_true")
    live.add_argument("--planner", choices=("public", "p1", "p2"), default="public")
    live.add_argument("--checkpoint-dir", type=Path)
    check = commands.add_parser("audit")
    check.add_argument("archive", type=Path)
    args = parser.parse_args()
    if args.command == "run":
        if args.archive.exists():
            parser.error("archive already exists")
        spec = project(args.seed, transfer=args.transfer)
        result = run(spec, args.planner, checkpoint_dir=args.checkpoint_dir)
        save(args.archive, dict(spec=spec, result=result))
    bundle = load(args.archive)
    print(wire(audit(**bundle)))


if __name__ == "__main__":
    main()
