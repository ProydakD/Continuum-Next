"""C: план, новый замер, автономный пересчёт, передача сообщений."""
import argparse
from pathlib import Path

from . import ARMS, BUDGET, first, score, second
from .plan import graphs, read, register
from .wire import canonical


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "run", "replay", "first", "second", "score", "edges"))
    parser.add_argument("--split", choices=("dev", "heldout"), required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--family")
    parser.add_argument("--arm", choices=ARMS, default="combined")
    parser.add_argument("--scenario", choices=("late", "known"), default="late")
    parser.add_argument("--budget", type=int, default=BUDGET)
    parser.add_argument("--reply1", type=Path)
    parser.add_argument("--reply2", type=Path)
    parser.add_argument("--actual-input", type=int)
    args = parser.parse_args()
    if args.action == "plan":
        return register(args.split)
    if args.action == "run":
        from .measure import run
        return run(args.split)
    if args.action == "replay":
        from .replay import replay
        return replay(args.split, args.out or Path("derived") / f"{args.split}_c")
    if args.action == "edges":
        from .edges import edges
        return edges(args.out or Path("counterexamples") / f"{args.split}_c")
    rows = [r for r in graphs(args.split) if r["family"] == args.family]
    if not rows:
        parser.error("Нужна семья из выбранной части корпуса")
    if args.action == "first":
        text = first(rows, args.arm, args.scenario, args.budget)
    else:
        if not args.reply1:
            parser.error("Нужен файл --reply1")
        reply = args.reply1.read_text(encoding="utf-8")
        if args.action == "second":
            text = second(rows, args.arm, reply, args.scenario, args.budget)
        else:
            if not args.reply2:
                parser.error("Нужен файл --reply2")
            key = read(Path("corpus/oracle") / args.split / "c_key.jsonl")
            text = canonical(score(rows, key, args.arm, reply, args.reply2.read_text(encoding="utf-8"),
                                   args.scenario, args.budget, actual_input=args.actual_input))
    if args.out:
        args.out.write_text(text, encoding="utf-8", newline="\n")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
