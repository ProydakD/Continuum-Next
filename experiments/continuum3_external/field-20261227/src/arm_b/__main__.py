"""План, измерения и автономный пересчёт исследовательской дорожки B."""
import argparse
from pathlib import Path
import sys

from .block import CONTROLS
from .trial import LAB, launch, plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    register = commands.add_parser("plan")
    run = commands.add_parser("run")
    score = commands.add_parser("score")
    check = commands.add_parser("diagnostics")
    for command in (register, run, score):
        command.add_argument("--split", required=True, choices=["dev", "heldout"])
    run.add_argument("--repo", type=Path, default=LAB.parents[2])
    run.add_argument("--resume", action="store_true")
    score.add_argument("--control", choices=CONTROLS)
    score.add_argument("--out", type=Path)
    check.add_argument("--out", type=Path, default=LAB / "counterexamples" / "dev_b")
    args = parser.parse_args()
    if args.command == "plan":
        plan(args.split)
    elif args.command == "run":
        sys.path.insert(0, str(args.repo.resolve()))
        import continuum_next
        if not Path(continuum_next.__file__).resolve().is_relative_to(args.repo.resolve() / "continuum_next"):
            parser.error("not the specified baseline repository")
        launch(args.split, resume=args.resume)
    elif args.command == "diagnostics":
        from .diagnostics import diagnostics
        diagnostics(args.out)
    else:
        if args.split == "heldout" and not args.control:
            parser.error("specify registered --control")
        from .scoring import score_split
        score_split(args.split, args.control, args.out or LAB / "derived" / (args.split + "_b"))


if __name__ == "__main__":
    main()
