"""Исполнитель прерывания на одноразовой копии журнала T6 SQL/1."""

import argparse
import json
import os
from pathlib import Path
import sys

from .journal import Journal


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("phase", choices=("before", "after"))
    args = parser.parse_args()
    if not args.path.is_file() or not args.path.stat().st_size:
        parser.error("provide a disposable, initialized copy")
    event = json.load(sys.stdin.buffer)

    class Interrupted(Journal):
        def _commit(self) -> None:
            if args.phase == "before":
                os._exit(71)
            super()._commit()
            os._exit(72)

    with Interrupted(args.path) as journal:
        journal.apply(event)
    raise RuntimeError("commit was not reached")


if __name__ == "__main__":
    main()
