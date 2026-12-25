"""CLI открытого опыта и воспроизведения ответов без сетевых вызовов."""

import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "plan", "score"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--role", choices=("primary", "replication"))
    for phase in ("observe", "probe", "patch"):
        parser.add_argument("--" + phase, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    inputs = [args.observe, args.probe, args.patch]
    if args.action == "run":
        if any(inputs) or args.role:
            parser.error("run takes the output directory only")
        from .runner import run
        run(args.output.resolve())
        return
    if args.action == "score" and not all(inputs):
        parser.error("score requires all three exports")
    if args.action == "plan" and (args.patch or (args.probe and not args.observe)):
        parser.error("plan takes a contiguous prefix of 0, 1 or 2 exports")
    from .models import replay
    replay(args.output.resolve(), [p for p in inputs if p], args.role)


if __name__ == "__main__":
    main()
