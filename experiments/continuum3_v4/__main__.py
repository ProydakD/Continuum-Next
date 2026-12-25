"""Автономные команды; только live допускает сеть."""
import argparse
from pathlib import Path

from . import pilot, suite
from .design import LIMITS, design
from .evidence import digest, require, save, wire


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("freeze", "prepare", "verify", "dry-run", "budget",
                                           "run", "status", "resume", "recount", "report", "journey", "live"))
    parser.add_argument("--root", type=Path)
    parser.add_argument("--vault", type=Path)
    parser.add_argument("--phase", choices=("open", "check", "final"), default="open")
    parser.add_argument("--private-seed", type=int)
    parser.add_argument("--pin")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--take", type=int)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--plan-sha256")
    args = parser.parse_args()
    action, root, vault = args.command, args.root, args.vault
    require(args.take is None or action in ("run", "resume"), "--take is only for local projects")
    require(args.env_file is None or action == "live", "offline commands never take credentials")
    if action == "freeze":
        plan = design(args.phase)
        save(args.out, plan)
        result = dict(pin=digest(plan), phase=args.phase, core=plan["core"])
    elif action == "journey":
        from .journey import execute
        result = {k: v["cost"] for k, v in execute(args.out)["branches"].items()}
    else:
        require(root and vault, "--root and --vault required")
        if action == "prepare":
            result = suite.prepare(root, vault, args.phase, args.pin, args.private_seed)
        elif action == "verify":
            result = suite.verify(root, vault)
        elif action == "status":
            result = suite.status(root, vault)
        elif action in ("dry-run", "budget"):
            index, _ = suite.load(root, vault)
            if action == "dry-run":
                result = pilot.audit(root / "pilot", suite.panel(root, vault, index), index["plan_sha256"])
            else:
                result = dict(limits=LIMITS, estimate=pilot.estimate(root / "pilot"),
                              plan_sha256=index["plan_sha256"])
        elif action in ("run", "resume"):
            result = suite.execute(root, vault, args.jobs, args.take, resume=action == "resume")
        elif action == "recount":
            result = suite.recount(root, vault, args.out, args.jobs)
        elif action == "report":
            from .analysis import report
            result = report(root, vault, args.audit, args.out)
        elif action == "live":
            from .reader import collect
            result = collect(root, vault, args.pin, args.plan_sha256, args.env_file)
    print(wire(result).decode("utf-8"))


if __name__ == "__main__":
    main()
