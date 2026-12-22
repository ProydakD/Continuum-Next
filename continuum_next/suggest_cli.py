"""Локальное чтение сигналов — только из явно указанного файла или stdin."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .store import Store
from .suggestions import AUTO_TYPES, MAX_BYTES, save_suggestions, suggest


def add_parsers(sub, save: argparse.ArgumentParser) -> None:
    preview = sub.add_parser("suggest", help="предложить основания по результатам проверок без публикации")
    preview.add_argument("task")
    for parser in (preview, save):
        source = parser.add_mutually_exclusive_group(required=parser is preview)
        source.add_argument("--signals", metavar="FILE", help="JSON-массив сигналов или - для stdin")
        source.add_argument("--from-watch", action="store_true", help="разобрать результаты заданий из --watch")
    approval = save.add_mutually_exclusive_group()
    approval.add_argument("--accept", metavar="DIGEST", help="принять просмотренные предложения (все без --group)")
    save.add_argument("--group", type=int, action="append", metavar="ID",
                      help="с --accept опубликовать только группу из suggest; можно повторять")
    approval.add_argument("--auto-type", action="append", choices=AUTO_TYPES,
                          help="записать только этот тип из сверенного отчёта, можно повторять")


def requested(args: argparse.Namespace) -> bool:
    return args.cmd == "suggest" or args.from_watch or any(
        getattr(args, field, None) is not None for field in ("signals", "auto_type", "accept", "group"))


def execute(store: Store, args: argparse.Namespace) -> dict:
    if not args.signals and not args.from_watch:
        raise ValueError("укажите --signals FILE или --from-watch")
    if args.cmd == "save" and (args.entries is not None or args.attach):
        raise ValueError("--signals и --from-watch несовместимы с --entries или --attach")
    if args.from_watch:
        if args.cmd == "save" and args.auto_type:
            raise ValueError("--from-watch требует ручного подтверждения через --accept")
        raw = None
    elif args.signals == "-":
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
    else:
        path = Path(args.signals)
        if not path.is_file():
            raise ValueError("--signals: ожидается обычный файл")
        with path.open("rb") as src:
            raw = src.read(MAX_BYTES + 1)
    if args.cmd == "suggest":
        return suggest(store, args.task, raw, args.workspace)
    return save_suggestions(store, args.task, raw, args.workspace, expected_revision=args.rev,
                            next_step=args.next, result=args.result, release=not args.keep,
                            accept=args.accept, auto_types=args.auto_type, groups=args.group,
                            version=args.version, conditions=args.conditions)
