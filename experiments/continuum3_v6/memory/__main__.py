"""Диагностика публичного Store: происхождение, этапы, rollback и восстановление."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import platform
import sqlite3
import tempfile

from . import provenance
from .control import ROOT, open_project, write_json
from .journal import _json
from .profile import trace
from .recovery import verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", required=True, type=Path)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=False)
    kit = args.kit
    role = Path(__file__).parent
    started = datetime.now(timezone.utc).isoformat()
    source = provenance(args.wheel)
    files = [*role.glob("*.py"), ROOT / "tests_transfer6/test_memory.py",
             *[ROOT / "experiments/continuum3_v5/memory" / name
               for name in ("crash.py", "history.py", "journal.py")],
             ROOT / "artifacts/continuum3-v5/roles/sql/SCHEMA.md",
             ROOT / "artifacts/continuum3-v5/assignments/V/projects.jsonl",
             *[path for name in ("sql", "oracle") for path in (role.parent / name).glob("*.py")]]
    code = {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in files}
    inputs = {name: sha256((kit / name).read_bytes()).hexdigest() for name in (
        "START.md", "TEAM.md", "agents/memory.toml", "research/II-PERFORMANCE.md",
        "tools/check_i_iii.py", "evidence/open-i-iii.json", "review272/replay_v.py")}
    write_json(out / "inputs.json", dict(kit=inputs, code=code, wheel=source))
    fixture = open_project(kit, out)
    with tempfile.TemporaryDirectory(dir=out) as folder:
        work = Path(folder)
        for label, instrument in (("plain", False), ("profile", True)):
            report = trace(work / f"{label}.db", args.wheel, fixture["commands"],
                           fixture["step_sha256"], instrument)
            if report["answers_sha256"] != fixture["reference_sha256"]:
                raise RuntimeError("open-II array mismatch")
            write_json(out / f"{label}.json", report)
        recovery = verify(work, args.wheel)
        write_json(out / "recovery.json", recovery)
    result = dict(started_utc=started, ended_utc=datetime.now(timezone.utc).isoformat(),
                  python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                  version=source["version"], wheel=source["sha256"],
                  open_answers=len(fixture["step_sha256"]), writer_commits=report["writers"],
                  crash_exits=[c["exit"] for c in recovery["crashes"]],
                  rollback=recovery["rollback"]["sql_calls"]["rollback"],
                  second_client=recovery["external"]["stale_cursor"])
    write_json(out / "summary.json", result)
    print(_json(result))


if __name__ == "__main__":
    main()
