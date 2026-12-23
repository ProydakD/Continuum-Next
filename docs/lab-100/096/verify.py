"""Проверка 2.4 → 2.5 → 2.4 на временных файлах. Нужна история Git."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[3]
BASE = "f1850a7b6f89eb8c21f8a6df639e2b5f94620585"
sys.path.insert(0, str(ROOT))
from tools.upgrade_check_231 import open_store, read, require


def historical(folder, db, seed=False):
    code = """import json, sys
sys.path.insert(0, sys.argv[1])
from tools.upgrade_check_231 import Path, seed, read, require, __version__
require(__version__ == '2.4.0', 'wrong historical package')
db = Path(sys.argv[2])
if sys.argv[3] == 'seed':
    seed(db)
print(json.dumps(read(db)))"""
    cmd = [sys.executable, "-B", "-I", "-c", code, str(folder), str(db), "seed" if seed else "read"]
    return json.loads(subprocess.check_output(cmd, cwd=folder, timeout=90))


def run():
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work)
        archive = folder / "base.zip"
        subprocess.run(["git", "archive", "-o", str(archive), BASE, "continuum_next",
                        "tools/upgrade_check_231.py"], cwd=ROOT, check=True, timeout=60)
        with ZipFile(archive) as files:
            files.extractall(folder)
        source = folder / "original.db"
        before = historical(folder, source, seed=True)
        digest = sha256(source.read_bytes()).digest()
        expected = dict(before, client="2.5.0")
        require(before["ready"] and read(source) == expected, "index or verdict changed on opening")
        control = open_store(source)
        results = {}
        for mode in ("backup", "direct", "staged"):
            copy = folder / (mode + ".db")
            control.backup(copy)
            current = open_store(copy)
            if mode != "backup":
                current.rebuild_index(staged=mode == "staged")
            require(read(copy) == expected and historical(folder, copy) == before, "mismatch: " + mode)
            key = current.create_task("Next", "Compare", "Inspect")["id"]
            current.claim_task(key, expected_revision=1)
            current.checkpoint_task(key, "Read", "Prepared", expected_revision=2)
            result = current.task_diff(key, from_revision=1, to_revision=3)
            require(result["journal_actions"] == {"claimed": 1, "checkpointed": 1}, "unexpected history")
            changed = read(copy)
            require(historical(folder, copy) == dict(changed, client="2.4.0"), "older reader diverged")
            results[mode] = changed["audit"]["events"]
        require(historical(folder, source) == before and sha256(source.read_bytes()).digest() == digest,
                "original changed")
        return dict(previous=BASE, original=before["audit"]["events"], copies=results,
                    actions=before["actions"], preserved=True, index_ready=True)


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True))
