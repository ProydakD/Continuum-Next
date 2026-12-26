"""Только открытая автономная серия VI и локальный повтор."""

import argparse
from pathlib import Path

from .audit import hashes, read_lines, verify
from .controls import controls
from .policy import encode
from .report import competition, latencies, report
from .series import run_split


def write(path, value):
    with path.open("xb") as file:
        file.write(encode(value) + b"\n")


def run(out):
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError("use a new or empty output directory")
    consumed = set()
    dev = run_split(out, "dev", None, consumed)
    check = run_split(out, "check", None, consumed)
    frozen = competition(check)
    write(out / "winner.json", frozen)
    write(out / "controls.json", controls(frozen["winner"]))
    admit = run_split(out, "admit", frozen["winner"], consumed)
    useful = {r["case"]: r["useful"] for r in read_lines(out / "admit-instruments.jsonl")}
    write(out / "summary.json", report(dev + check + admit, useful))
    write(out / "latencies-ns.json", latencies(read_lines(out / "assignments.jsonl"),
                                              read_lines(out / "timings.jsonl")))
    write(out / "hashes.json", hashes(out))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path)
    mode.add_argument("--replay", type=Path)
    parser.add_argument("--expected", help="SHA-256 зафиксированного hashes.json для --replay")
    args = parser.parse_args()
    if args.out:
        if args.expected:
            parser.error("--expected requires --replay")
        run(args.out)
    print(encode(verify(args.out or args.replay, args.expected)).decode())


if __name__ == "__main__":
    main()
