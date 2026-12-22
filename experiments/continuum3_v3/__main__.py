"""python -B -X utf8 -m experiments.continuum3_v3 --help"""
import argparse
from pathlib import Path
import sys

from . import series
from .codec import load, require, save, wire


def main():
    parser = argparse.ArgumentParser(description="continuum.transfer/3: автономный стенд, без сети")
    parser.add_argument("command", choices=["prepare", "check", "run", "resume", "audit", "status",
                                           "report", "estimate", "clearance", "joint", "acceptance"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--split", choices=series.design.COUNTS)
    parser.add_argument("--salt")
    parser.add_argument("--prior", type=Path)
    parser.add_argument("--reviews", type=Path, nargs=2)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--stop-after", type=int)
    args = parser.parse_args()
    command, folder = args.command, args.folder
    if command == "prepare":
        require(args.split and args.salt, "need --split and --salt")
        result = series.prepare(folder, args.split, args.salt, args.prior)
    elif command == "check":
        result = series.check(folder)
    elif command in ("run", "resume"):
        result = series.run(folder, command, args.stop_after, args.jobs)
    elif command == "audit":
        result = series.audit(folder, args.jobs)
    elif command == "status":
        result = series.status(folder)
    elif command == "report":
        series.audit(folder, args.jobs)
        result = load(folder / "result.json")["summary"]
    elif command == "estimate":
        from .l import estimate
        result = estimate(folder)
    elif command == "clearance":
        require(args.reviews, "missing V1/V2")
        series.audit(folder / "open", args.jobs)
        series.audit(folder / "selection", args.jobs)
        result = series.clearance(folder / "open", folder / "selection", args.reviews)
        save(folder / "clearance.json", result)
    elif command == "joint":
        from . import joint
        _, _inputs = series.inspect(folder)
        planner = load(folder / "result.json")["summary"]["planner"]
        path = folder / "joint.json.gz"
        if not path.exists():
            save(path, joint.run("strong" if planner == "public" else planner))
        result = joint.audit(load(path))
    else:
        from . import acceptance
        result = acceptance.collect(folder)
    print(wire(result))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, FileNotFoundError, FileExistsError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
