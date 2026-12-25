"""Пересчёт открытых контрольных данных, без создания очередей и без обращения к сети."""

import argparse
from datetime import datetime, timezone
from pathlib import Path

from .__main__ import checksum
from .controllers import BRANCHES, load_choices
from .protocol import canonical, require
from .series import Study, read_worlds, run


def controls(study, worlds_path, journal_path):
    primary, baseline = BRANCHES[study]
    journal = load_choices(study, journal_path, baseline)
    config = Study(study, "check", f"open-{study}")
    rows = list(read_worlds(worlds_path))
    expected = {(r["project"], r["case"], step) for r in rows
                for step in range(len(r["visible"]["steps"]) if study == "I" else 1)}
    require(set(journal) == expected, "different_assignments")
    reports = {}
    for mode in ("off", "shadow", "replay", "sandbox"):
        result = run(config, rows, journal=journal, mode=mode,
                     provider=None if mode == "off" else "decisions")
        require(result["counts"]["steps"] == len(expected), "missing_steps")
        reports[mode] = result
    stamps = {r["native_sha256"] for r in reports.values()} | {reports["sandbox"]["sandbox_sha256"]}
    require(len(stamps) == 1, "trajectory_changed")
    return dict(study=study, projects=len({r["project"] for r in rows}), cases=len(rows),
                native=primary, baseline=baseline, journal_sha256=checksum(journal_path),
                worlds_sha256=checksum(worlds_path), autonomous=True, network_calls=0,
                all_trajectories_equal=True, measurements=reports)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--study", choices=BRANCHES, required=True)
    cli.add_argument("--worlds", type=Path, required=True)
    cli.add_argument("--journal", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    result = controls(args.study, args.worlds, args.journal)
    result["finished"] = datetime.now(timezone.utc).isoformat()
    args.out.write_text(canonical(result) + "\n", encoding="utf-8", newline="\n")
    print(args.study, canonical(result["measurements"]["shadow"]["counts"]))
    print("path_sha256", result["measurements"]["off"]["native_sha256"])
