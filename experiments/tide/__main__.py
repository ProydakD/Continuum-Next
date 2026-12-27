"""Опыт 3.0: не совет, а две пары измерений, опровергающие общий совет."""
import argparse
from importlib import import_module
import json
import sys

from .reversals import reversals


def demo():
    measure = import_module("experiments.tide.121.run").measure
    return [
        dict(session="watch-on" if row["watch"] else "watch-off",
             factors={k: v for k, v in row.items() if k != "action"},
             outcome=row["action"] == "use")
        for row in measure()
    ]


def unique_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="временные Store, итог — action=use")
    mode.add_argument("--stdin", action="store_true", help="массив измерений JSON в UTF-8")
    args = parser.parse_args()
    if args.demo:
        rows = demo()
    else:
        raw = sys.stdin.buffer.read(4_194_305)
        if len(raw) > 4_194_304:
            parser.error("input exceeds 4 MiB")
        try:
            rows = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_keys)
        except (ValueError, RecursionError) as exc:
            parser.error(f"invalid JSON: {exc}")
    try:
        cards = reversals(rows)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(dict(observations=len(rows), scope="observed_only", cards=cards), sort_keys=True))


if __name__ == "__main__":
    main()
