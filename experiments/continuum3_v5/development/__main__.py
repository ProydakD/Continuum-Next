"""Исполнять отдельные фазы VI без сети. Сетевой ввод-вывод только в transport."""
import argparse
import json
from pathlib import Path

from .experiment import advance, grade, plan, read, sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    phases = parser.add_subparsers(dest="action", required=True)
    create = phases.add_parser("prepare")
    create.add_argument("out", type=Path)
    create.add_argument("corpus", type=Path)
    create.add_argument("stage", choices=("dev", "check", "final"))
    create.add_argument("series")
    create.add_argument("seed", type=int)
    create.add_argument("--control", type=Path)
    create.add_argument("--index-sha256", required=True)
    for name in ("step", "grade"):
        phase = phases.add_parser(name)
        phase.add_argument("out", type=Path)
        phase.add_argument("corpus", type=Path)
        phase.add_argument("judge", type=Path)
        phase.add_argument("--manifest-sha256", required=True)
    count = phases.add_parser("export")
    count.add_argument("out", type=Path)
    count.add_argument("tables", type=Path)
    audit = phases.add_parser("replay")
    audit.add_argument("tables", type=Path)
    args = parser.parse_args()
    if args.action == "prepare":
        index = args.corpus / "results/index.json"
        if sha(index) != args.index_sha256:
            raise ValueError("unapproved index")
        selected = [r for r in read(index) if r["split"] == args.stage]
        if args.control:
            item = read(args.control)
            if args.stage != "dev" or [r["case"] for r in selected] != [item["case"]]:
                raise ValueError("wrong control")
            selected[0]["control"] = item["requirement"]
        result = plan(args.out, dict(stage=args.stage, series=args.series, cases=selected),
                      args.corpus, args.seed)
    elif args.action in ("step", "grade"):
        from ..js_eval import Judge
        judge = Judge(args.corpus, args.judge, expected_manifest_sha256=args.manifest_sha256)
        op = advance if args.action == "step" else grade
        result = op(args.out, args.out / "queue.sqlite", judge)
    else:
        from .analysis import export, replay
        result = export(args.out, args.tables) if args.action == "export" else replay(args.tables)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
