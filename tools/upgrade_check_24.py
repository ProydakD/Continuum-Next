"""Проверка 2.3.1 → текущий клиент. Только временные БД, нужен Git с предыдущим ядром."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from continuum_next import __version__
from tools.upgrade_check_231 import open_store, read, require

ROOT = Path(__file__).resolve().parents[1]
BASE = "365d2af59e15aec4da83a89fc8bb033c8ad70968"


def previous(root: Path, path: Path, create: bool) -> dict:
    code = """import json, sys
sys.path.insert(0, sys.argv[1])
from tools import upgrade_check_231 as check
check.require(check.__version__ == '2.3.1', 'wrong historical client')
path = check.Path(sys.argv[2])
if sys.argv[3] == 'seed':
    check.seed(path)
print(json.dumps(check.read(path)))"""
    return json.loads(subprocess.check_output([sys.executable, "-B", "-I", "-X", "utf8", "-c", code,
                                              str(root), str(path), "seed" if create else "read"],
                                             cwd=root, timeout=90))


def run():
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        archive = root / "client.zip"
        subprocess.run(["git", "archive", "--format=zip", "-o", str(archive), BASE,
                        "continuum_next", "tools/upgrade_check_231.py"], cwd=ROOT, check=True, timeout=60)
        with ZipFile(archive) as files:
            files.extractall(root)
        original = root / "original.db"
        before = previous(root, original, True)
        require(before["ready"], "missing original search index")
        digest = sha256(original.read_bytes()).hexdigest()
        source = open_store(original)
        expected = dict(before, client=__version__)
        sizes = {}
        for mode in ("direct", "staged", "upgrade"):
            path = root / f"{mode}.db"
            if mode == "upgrade":
                report = source.upgrade_copy(path)
                require(report["previous_schema"] == report["schema"] == 3, "unexpected migration")
            else:
                source.backup(path)
                require(read(path) == dict(expected, ready=False), "wrong fallback before reindex")
                open_store(path).rebuild_index(staged=mode == "staged")
            require(read(path) == expected, "changed events, audit or actions after " + mode)
            client = open_store(path)
            rules = client.project_rules(version="v1", conditions="prod", with_origin=True)["rules"]
            require(len(rules) == 4 and all(r["usable"] and not r["usable_with_origin"] for r in rules),
                    "lost origin or confused withdrawal with local invalidation")
            key = rules[0]["id"]
            exported = root / f"{mode}.jsonl"
            size = client.export_history(key, exported)
            require(source.check_history(key, exported)["sha256"] == size["sha256"], "history changed")
            sizes[mode] = size["bytes"]
            client.create_task("After", "Copy only", "Verify")
            require(client.audit()["events"] == before["audit"]["events"] + 1, "new write missing")
        require(previous(root, original, False) == before and sha256(original.read_bytes()).hexdigest() == digest,
                "rollback failed")
        return dict(previous=BASE, client=__version__, history_bytes=sizes, events=before["audit"]["events"],
                    rules=4, versions=3, rollback=True, unchanged_events=True, schema=3)


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True))
