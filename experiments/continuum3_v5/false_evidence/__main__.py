import argparse
import json
import sys
from pathlib import Path


def main():
    if sys.argv[1:2] == ["batch"]:
        from .batch import batch
        print(json.dumps(batch(sys.argv[2:]), ensure_ascii=False, sort_keys=True))
        return
    parser = argparse.ArgumentParser(description="Transfer5 / II")
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("assign", "plan", "observe", "answer", "score", "controls", "historic"):
        sub = commands.add_parser(name)
        if name in ("assign", "observe", "score"):
            sub.add_argument("input", type=Path)
        sub.add_argument("out", type=Path)
        if name == "assign":
            sub.add_argument("--split", choices=("dev", "check", "final"), required=True)
            sub.add_argument("--freeze", type=Path)
        if name == "plan":
            sub.add_argument("--scratch", type=Path)
            sub.add_argument("--workers", type=int, default=1)
        if name == "score":
            sub.add_argument("--recount", type=Path, help="новая папка для повторного расчёта")
    args = parser.parse_args()
    if args.action == "assign":
        from .controller import assign
        result = assign(args.input, args.out, args.split, args.freeze)
    elif args.action == "plan":
        from .runner import plan
        result = plan(args.out, args.scratch or args.out / "public", args.workers)
    elif args.action == "observe":
        from .controller import observe
        result = observe(args.input, args.out)
    elif args.action == "answer":
        from .runner import answer
        result = answer(args.out)
    elif args.action == "score":
        from .analysis import score
        result = score(args.input, args.out, args.recount)
    elif args.action == "controls":
        from .controls import controls
        result = controls(args.out)
    else:
        from .historic import reproduce
        result = reproduce(args.out)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
