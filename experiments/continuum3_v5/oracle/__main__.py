"""Автономная сертификация полного блока. Выход содержит ответы судьи."""

import argparse
import json
from pathlib import Path

from . import certify_many, verify_rules
from .validation import canonical, require


def _unique(pairs):
    record = dict(pairs)
    require(len(record) == len(pairs), "повтор ключа JSON")
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", choices=("I", "II", "III", "IV"))
    parser.add_argument("source", type=Path)
    parser.add_argument("certificates", type=Path)
    parser.add_argument("--rules", type=Path, help="Сверить производные III перед выпуском сертификатов")
    args = parser.parse_args()
    with args.source.open(encoding="utf-8") as source:
        rows = (json.loads(line, object_pairs_hook=_unique) for line in source)
        results = certify_many(args.study, rows)
    summary = {"study": args.study, "certified": len(results)}
    if args.rules is not None:
        with args.rules.open(encoding="utf-8") as source:
            rules = (json.loads(line, object_pairs_hook=_unique) for line in source)
            summary.update(verify_rules(results, rules))
    with args.certificates.open("xb") as target:
        for result in results:
            target.write(canonical(result) + b"\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
