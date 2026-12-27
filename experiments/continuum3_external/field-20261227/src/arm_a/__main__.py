"""Локальный файловый интерфейс. Задания участникам передаёт только оркестратор."""
import argparse
import json
from pathlib import Path

from . import ARMS, REPEATS, advance, begin, choose_control, estimate, export, fit
from .evidence import compact
from .report import CONTROLS, read_rows


def _object(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _message(directory, stem, message, metadata):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{stem}.txt").write_bytes(message.encode())
    (directory / f"{stem}.json").write_bytes((compact(metadata) + "\n").encode())
    print(metadata["input_hash"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    steps = parser.add_subparsers(dest="step", required=True)
    arguments = dict(
        begin=("cards", "out_dir"),
        advance=("plan", "checks", "first", "out_dir"),
        estimate=("plan", "selection", "key", "first", "final", "out"),
        fit=("cards", "key", "rows", "contrast_cards", "contrast_key", "out"),
        choose_control=("rows",), export=("rows", "out_dir"),
    )
    for name, paths in arguments.items():
        cmd = steps.add_parser(name)
        for arg in paths:
            cmd.add_argument(arg, type=Path)
        if name == "begin":
            cmd.add_argument("--arm", choices=("donor", *ARMS), required=True)
            cmd.add_argument("--repeat", choices=REPEATS, required=True)
            cmd.add_argument("--training", type=Path)
        if name == "export":
            cmd.add_argument("--control", choices=CONTROLS, required=True)
    args = parser.parse_args()
    if args.step == "begin":
        training = _object(args.training) if args.training else None
        _message(args.out_dir, "plan", *begin(read_rows(args.cards), args.arm, args.repeat, training))
    elif args.step == "advance":
        _message(args.out_dir, "selection", *advance(_object(args.plan), read_rows(args.checks),
                                                     args.first.read_bytes()))
    elif args.step == "estimate":
        rows = estimate(_object(args.plan), _object(args.selection), read_rows(args.key),
                        args.first.read_bytes(), args.final.read_bytes())
        args.out.write_bytes("".join(compact(r) + "\n" for r in rows).encode())
    elif args.step == "fit":
        training = fit(read_rows(args.cards), read_rows(args.key), read_rows(args.rows),
                       read_rows(args.contrast_cards), read_rows(args.contrast_key))
        args.out.write_bytes((compact(training) + "\n").encode())
    elif args.step == "choose_control":
        print(choose_control(read_rows(args.rows)))
    elif args.step == "export":
        print(compact(export(args.rows, args.control, args.out_dir)["primary"]))


if __name__ == "__main__":
    main()
