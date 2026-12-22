"""Подготовить или проверить парный пилот. Запуск из CLI — только имитация."""
import argparse
from pathlib import Path

from ..codec import wire
from . import estimate, execute, inspect, preflight, prepare


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "check", "estimate", "run", "resume", "audit", "status"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--salt")
    parser.add_argument("--stop-after", type=int)
    parser.add_argument("--external", action="store_true", help="только чтение внешнего журнала")
    args = parser.parse_args()
    if args.external and args.command not in ("audit", "status"):
        parser.error("--external requires audit or status")
    if args.command == "prepare":
        result = dict(plan=prepare(args.folder, args.salt), api_calls=0)
    elif args.command == "check":
        result = preflight(inspect(args.folder)[1])
    elif args.command == "estimate":
        result = estimate(args.folder)
    else:
        result = execute(args.folder, args.command, mode="external" if args.external else "simulation",
                         stop_after=args.stop_after)
    print(wire(result))


if __name__ == "__main__":
    main()
