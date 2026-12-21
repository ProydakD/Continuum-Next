"""Локальная сверка движения товара и фактического пересчёта по двум CSV."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from typing import Iterator

from policy import balances, differences, quantities
from records import Count, Difference, Event


_INSTANT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
                      r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])")
_KEY = re.compile(r"[\w][\w.:\-]{0,95}")


def instant(value: str) -> datetime:
    if not _INSTANT.fullmatch(value):
        raise ValueError("ожидается время с часовым поясом, например 2026-12-01T10:00:00Z")
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc)
    except (ValueError, OverflowError) as error:
        raise ValueError("недопустимая дата или время") from error


def key(value: str) -> str:
    if not _KEY.fullmatch(value):
        raise ValueError("неверный идентификатор склада, события или товара")
    return value


def number(value: str, minimum: int | None = None) -> int:
    if not re.fullmatch(r"[+-]?[0-9]{1,14}", value):
        raise ValueError("ожидается целое число, до 14 цифр")
    result = int(value)
    if minimum is not None and result < minimum:
        raise ValueError(f"число должно быть не меньше {minimum}")
    return result


def load_csv(path: Path, record: type[Event] | type[Count]) -> Iterator[Event | Count]:
    with path.open(encoding="utf-8-sig", newline="") as src:
        reader = csv.reader(src, strict=True)
        try:
            if next(reader, None) != list(record._fields):
                raise ValueError("ожидается заголовок " + ",".join(record._fields))
            for row in reader:
                if len(row) != len(record._fields):
                    raise ValueError("неверное количество колонок")
                if record is Event:
                    yield Event(key(row[0]), key(row[1]), key(row[2]), instant(row[3]), number(row[4]))
                else:
                    yield Count(key(row[0]), key(row[1]), number(row[2], 1), number(row[3], 0))
        except (ValueError, csv.Error) as error:
            raise ValueError(f"{path.name}:{reader.line_num}: {error}") from error


def reconcile(events: Path, counts: Path, cutoff: datetime) -> list[Difference]:
    expected = balances(load_csv(events, Event), cutoff)
    observed = quantities(load_csv(counts, Count))
    return differences(expected, observed)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("events", type=Path, help="движения и входящие остатки")
    parser.add_argument("counts", type=Path, help="результат инвентаризации")
    parser.add_argument("--as-of", required=True, help="момент сверки, например 2026-12-01T10:00:00Z")
    parser.add_argument("--format", choices=("json", "csv"), default="json")
    parser.add_argument("--only-differences", action="store_true", help="пропустить совпавшие позиции")
    args = parser.parse_args(argv)
    try:
        cutoff = instant(args.as_of)
        rows = reconcile(args.events, args.counts, cutoff)
    except (ValueError, OSError) as error:
        print(f"Ошибка сверки: {error}", file=sys.stderr)
        return 2
    summary = Counter(row.status for row in rows)
    visible = [r for r in rows if r.status != "ok"] if args.only_differences else rows
    if args.format == "csv":
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(Difference._fields)
        writer.writerows(visible)
    else:
        print(json.dumps({"as_of": cutoff.isoformat(), "summary": summary,
                          "rows": [r._asdict() for r in visible]}, ensure_ascii=False, indent=2))
    return 0 if summary["ok"] == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
