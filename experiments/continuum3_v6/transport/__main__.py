"""Автономные операции с очередью Transfer6. Режима отправки нет."""

import argparse
import sqlite3
import sys
from pathlib import Path

from . import encode
from .queue import freeze, verify


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--out", type=Path, help="новый каталог")
    modes.add_argument("--verify", type=Path, help="проверить существующую очередь")
    parser.add_argument("--input", type=Path, action="append", help="открытый JSONL")
    parser.add_argument("--expected", help="зафиксированный SHA-256 manifest.json")
    parser.add_argument("--exercise", action="store_true", help="проверить локальный дублёр")
    args = parser.parse_args()
    try:
        if args.exercise:
            if not args.out or args.input or args.expected:
                parser.error("--exercise требует только --out")
            from .exercise import exercise
            result = exercise(args.out)
        elif args.verify:
            result = verify(args.verify, args.expected, args.input)
        else:
            if not args.input or args.expected:
                parser.error("--out требует --input без --expected")
            result = freeze(args.out, args.input)
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        # Не раскрываем путь к входам или фрагмент ошибочного тела.
        print(f"rejected: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(encode(result).decode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
