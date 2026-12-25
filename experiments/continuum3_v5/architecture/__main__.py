"""Этапы V. Входы и результаты никогда не перезаписываются."""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import platform
import sqlite3

from . import run, series, workloads


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("calibrate", "durability", "prepare", "execute", "controls"))
    parser.add_argument("--split", choices=("dev", "check", "final"))
    parser.add_argument("--seed", type=int)
    parser.add_argument("--n", type=int)
    parser.add_argument("--lock")
    parser.add_argument("--panels", type=Path, default=Path("panels"))
    parser.add_argument("--output", type=Path, default=Path("out"))
    args = parser.parse_args()
    args.output.mkdir()
    run.write_json(args.output / "system.json", dict(
        started=datetime.now(timezone.utc).isoformat(),
        python=platform.python_version(), sqlite=sqlite3.sqlite_version, platform=platform.platform(),
        cpu=next((x for x in Path("/proc/cpuinfo").read_text().splitlines() if x.startswith("model name")), None),
        memory=Path("/proc/meminfo").read_text().splitlines()[0],
        filesystem=next(x.split()[2] for x in Path("/proc/mounts").read_text().splitlines()
                        if x.split()[1] == "/")))
    if args.stage == "calibrate":
        run.calibrate(args.output, args.panels)
    elif args.stage == "durability":
        run.durability(args.output)
    elif args.stage == "prepare":
        if None in (args.split, args.seed, args.n):
            parser.error("prepare needs --split, --seed and --n")
        workloads.prepare(args.output, args.split, args.seed, args.n)
    elif args.stage == "execute":
        series.execute(args.output, args.panels, args.lock)
    elif args.stage == "controls":
        from .controls import controls
        controls(args.output)


if __name__ == "__main__":
    main()
