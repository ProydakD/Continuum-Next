"""Проверка команд перехода и отката в двух уже установленных окружениях без смены профиля."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile

FIXTURE = Path(__file__).resolve().parents[2] / "tools" / "upgrade_check_231.py"
PROGRAM = """
from pathlib import Path
import json, runpy, sys
import continuum_next
assert Path(continuum_next.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
functions = runpy.run_path(sys.argv[1])
file, action = Path(sys.argv[2]), sys.argv[3]
if action == 'create':
    functions['seed'](file)
if action == 'write':
    functions['open_store'](file).create_task('new edition', 'verify', 'test')
else:
    print(json.dumps(functions['read'](file, legacy=action in ('create', 'rollback'))))
"""


def run(old, new):
    with tempfile.TemporaryDirectory() as work:
        base = Path(work)
        source, copy = base / "old.db", base / "current.db"

        def call(py, *args):
            return subprocess.check_output([py, "-I", "-B", "-X", "utf8", *args], cwd=work, encoding="utf-8").strip()

        def fixture(py, db, action):
            raw = call(py, "-c", PROGRAM, FIXTURE, db, action)
            return json.loads(raw) if raw else None

        def cli(py, db, *args):
            return call(py, "-m", "continuum_next", "--json", "--db", db, "--workspace", "lab", *args)

        versions = [call(py, "-m", "continuum_next", "--version") for py in (old, new)]
        if versions != ["continuum-next 2.3.0", "continuum-next 2.3.1"]:
            raise ValueError("specify two distinct installed clients in order")
        original = fixture(old, source, "create")
        saved = sha256(source.read_bytes()).hexdigest()
        before = json.loads(cli(new, source, "audit"))
        call(new, "-m", "continuum_next", "--db", source, "upgrade", copy)
        post = json.loads(cli(new, copy, "audit", "--anchor", before["anchor"], "--diagnostics"))
        after = fixture(new, copy, "verify")
        config = json.loads(cli(new, copy, "mcp-config"))
        args = config["args"]
        if not (original["audit"] == before == after["audit"] and after["events"] == original["events"]
                and post["index_ready"] and after["ready"] and Path(config["command"]) == new
                and Path(args[args.index("--db") + 1]) == copy and args[args.index("--workspace") + 1] == "lab"):
            raise ValueError("copy or client mismatch")
        fixture(new, copy, "write")
        later = json.loads(cli(new, copy, "audit"))
        rollback = json.loads(cli(old, source, "audit", "--anchor", before["anchor"]))
        if (later["events"] != before["events"] + 1 or rollback != before
                or fixture(old, source, "rollback") != original or sha256(source.read_bytes()).hexdigest() != saved):
            raise ValueError("rollback changed original state")
        return dict(clients=versions, before=before, index_ready=after["ready"], config_points_to_copy=True,
                    copy_after_write=later, old_file_unchanged=True, rollback=rollback,
                    old_actions=original["actions"]["v2"], new_actions=after["actions"]["v2"])


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: installed.py OLD_PYTHON NEW_PYTHON")
    print(json.dumps(run(*(Path(p).absolute() for p in sys.argv[1:])), indent=2))
