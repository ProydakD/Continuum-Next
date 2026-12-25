"""python -m experiments.continuum3_v5.routing --help"""

import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="IV: выбор следующего локального измерения")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("assign", "observe", "score", "prepare", "choose", "controls"):
        cmd = sub.add_parser(name)
        if name in ("assign", "observe", "score"):
            cmd.add_argument("input", type=Path)
        cmd.add_argument("out", type=Path)
        if name == "assign":
            cmd.add_argument("--split", choices=("dev", "check", "final"), required=True)
            cmd.add_argument("--freeze", type=Path)
        if name == "score":
            cmd.add_argument("--tables", type=Path)
        if name in ("prepare", "choose"):
            cmd.add_argument("--scratch", type=Path)
    args = parser.parse_args()
    if args.command == "assign":
        from .assign import assign
        result = assign(args.input, args.out, args.split, args.freeze)
    elif args.command in ("prepare", "choose"):
        from .history import prepare, choose
        func = prepare if args.command == "prepare" else choose
        result = func(args.out, args.scratch or args.out)
    elif args.command == "observe":
        from .controller import observe
        result = observe(args.input, args.out)
    elif args.command == "score":
        from .score import score
        result = score(args.input, args.out, args.tables)
    else:
        from .controls import controls
        result = controls(args.out)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
