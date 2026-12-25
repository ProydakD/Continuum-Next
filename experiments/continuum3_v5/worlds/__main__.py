"""Потоковая выгрузка JSONL с защитой от перезаписи."""

import argparse
import hashlib
import json
from pathlib import Path

from . import generate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", choices=("I", "II", "III", "IV"))
    parser.add_argument("split", choices=("dev", "check", "final"))
    parser.add_argument("seed", type=int)
    parser.add_argument("n", type=int)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.n < 1:
        parser.error("n must be positive")
    digest = hashlib.sha256()
    count = 0
    with args.output.open("xb") as out:
        for row in generate(args.study, args.split, args.seed, args.n):
            payload = (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
            out.write(payload)
            digest.update(payload)
            count += 1
    print(json.dumps(dict(study=args.study, split=args.split, n=args.n, rows=count,
                          sha256=digest.hexdigest(), output=str(args.output.resolve()))))


if __name__ == "__main__":
    main()
