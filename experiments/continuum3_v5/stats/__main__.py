"""Автономные команды для работы только с проверенными проекциями."""

import argparse
import json
from pathlib import Path

from . import analyze, plan, read_panel
from .bounds import TAIL


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("plan", "analyze"):
        action = actions.add_parser(name)
        action.add_argument("input", type=Path)
        action.add_argument("--descriptive", action="store_true")
        if name == "plan":
            action.add_argument("--available", type=int)
        else:
            action.add_argument("--expected", type=int, required=True)
            action.add_argument("--roster", type=Path)
            action.add_argument("--design", type=Path)
    actions.add_parser("coverage")
    frame = actions.add_parser("vi-frame")
    frame.add_argument("families", type=int, nargs="+")
    parser.add_argument("--output", type=Path, help="new UTF-8 output file (before subcommand)")
    args = parser.parse_args()
    if args.action == "coverage":
        from .coverage import coverage

        result = coverage()
    elif args.action == "vi-frame":
        from .power import vi_frame

        result = {"scenario_only": True, "one_binary_pair_per_family": True,
                  "frames": [vi_frame(n) for n in args.families]}
    elif args.action == "plan":
        panel = read_panel(args.input, descriptive=args.descriptive)
        result = plan(panel, args.available)
    else:
        roster = json.loads(args.roster.read_text(encoding="utf-8")) if args.roster else None
        panel = read_panel(args.input, expected=args.expected, roster=roster,
                           descriptive=args.descriptive)
        if args.design:
            design = json.loads(args.design.read_text(encoding="utf-8"))
            if design["planned_n"] != panel.n or any(
                design[k] != v for k, v in panel.identity.items()
            ):
                parser.error("design mismatch: size, study, model or frozen comparator")
            if design["check_sha256"] == panel.source_sha256:
                parser.error("check file reused as final")
            if design["tail"] != (0.025 if panel.descriptive else TAIL):
                parser.error("tail mismatch")
        result = analyze(panel)
    text = json.dumps(result, indent=2, allow_nan=False, ensure_ascii=False)
    if args.output:
        with args.output.open("x", encoding="utf-8", newline="\n") as out:
            print(text, file=out)
    else:
        print(text)


if __name__ == "__main__":
    main()
