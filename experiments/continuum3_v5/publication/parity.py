"""Вторичный автономный контроль: копии после закрытия серий, без реальных рекомендаций."""
from argparse import ArgumentParser
from pathlib import Path
import json
import sys

from ..adviser.controllers import BRANCHES, load_choices
from ..adviser.series import Study, read_worlds, run
from .audit import require, sha


def no_transport(event, args):
    if event.startswith("socket.") or event in ("subprocess.Popen", "os.system"):
        raise RuntimeError("no network or child processes in parity audit")


def paired(study, source, journal_path, allocations):
    lock = json.loads((allocations / (study + "-assignments.json")).read_bytes())
    outcome = json.loads((allocations / (study + "-outcomes.json")).read_bytes())
    require(lock["source"] == sha(source) == outcome["source"], "different world file")
    name = {"I": "raw.jsonl.gz", "II": "events.jsonl", "IV": "runs.zip"}[study]
    require(sha(journal_path) == outcome["artifacts"][name], "different decision log")
    native, baseline = BRANCHES[study]
    journal = load_choices(study, journal_path, baseline)
    projects = set()
    seen = set()
    n = 0
    for row in read_worlds(source):
        project, case = row["project"], row["case"]
        projects.add(project)
        require((project, case) not in seen, "duplicate case")
        seen.add((project, case))
        count = len(row["visible"]["steps"]) if study == "I" else 1
        for i in range(count):
            require((project, case, i) in journal, "missing precommitted probe")
        n += count
    require(len(projects) == lock["check"]["n"] and len(seen) == lock["check"]["distinct_cases"]
            and len(journal) == n, "unexpected size")
    config = Study(study, "final", "parity-" + study)
    results = {}
    for mode in ("off", "shadow", "replay", "sandbox"):
        result = run(config, read_worlds(source), journal=journal, mode=mode,
                     provider=None if mode == "off" else "decisions")
        require(result["counts"]["steps"] == n, "incomplete run")
        results[mode] = result
        print(study, mode, n, result["native_sha256"], flush=True)
    hashes = {x["native_sha256"] for x in results.values()} | {results["sandbox"]["sandbox_sha256"]}
    require(len(hashes) == 1, "changed native trajectory")
    return dict(study=study, projects=len(projects), cases=len(seen), native=native, baseline=baseline,
                journal_sha256=sha(journal_path), worlds_sha256=sha(source), autonomous=True,
                network_calls=0, all_trajectories_equal=True, measurements=results,
                purpose="post-hoc non-interference audit, model quality unknown")


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("study", choices=BRANCHES)
    for key in ("source", "journal", "locks", "output"):
        cli.add_argument(key, type=Path)
    args = cli.parse_args()
    sys.addaudithook(no_transport)
    checks = paired(args.study, args.source, args.journal, args.locks)
    with args.output.open("xb") as file:
        file.write((json.dumps(checks, sort_keys=True, indent=2, allow_nan=False) + "\n").encode())
