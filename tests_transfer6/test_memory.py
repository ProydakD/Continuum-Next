"""Вне продуктового suite. Проверка FULL в интерпретаторе без импорта checkout."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
ACCEPTED = ROOT / "artifacts/cn-273/accepted/wheel/continuum_next-2.7.3-py3-none-any.whl"


class MemoryTest(unittest.TestCase):
    def test_isolated_wheel(self):
        command = [sys.executable, "-B", "-X", "utf8", "-m", "tests_transfer6.test_memory", "--probe"]
        result = subprocess.run(command, cwd=ROOT, capture_output=True, timeout=180)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        output = json.loads(result.stdout)
        self.assertEqual(output["version"], "2.7.3" if ACCEPTED.is_file() else "2.7.2")
        self.assertEqual(output["batch_len"], 4)
        self.assertEqual(output["cursor"], {"rev": 3, "error": "stale_cursor"})
        self.assertEqual(output["rollbacks"], 1)


def probe(work):
    from experiments.continuum3_v6.memory import Journal, load_store
    from experiments.continuum3_v6.memory.recovery import BASE, FEE, SELECT, WITHDRAW, other_client, rollback

    test = unittest.TestCase()
    wheel = ACCEPTED if ACCEPTED.is_file() else None
    fake = work / ACCEPTED.name
    fake.write_bytes(b"not the accepted wheel")
    with test.assertRaisesRegex(RuntimeError, "SHA-256"):
        load_store(fake)
    core = load_store(wheel)
    test.assertIn(".whl", str(core.__file__))
    db = work / "batch.db"
    commands = [BASE, FEE, WITHDRAW, {**BASE, "id": "copy", "source": "other"}]
    with Journal(db, wheel=wheel) as journal:
        expected = [dict(rev=i, repeated=False) for i in range(1, 5)]
        test.assertEqual(journal.apply_history(commands), expected)
        test.assertEqual(journal.metrics()["writes"]["checkpointed"], 1)
        with test.assertRaises(ValueError):
            journal.query({**SELECT, "at": 1})
    with Journal(db, wheel=wheel) as reopened:
        test.assertEqual(reopened.query(dict(op="changes", after=1, limit=2)),
                         dict(rev=4, events=commands[1:3], next=3))
        test.assertEqual(reopened.apply(BASE), dict(rev=1, repeated=True))
        with test.assertRaises(ValueError):
            reopened.apply({**BASE, "payload": 999})
        test.assertEqual(reopened.query(SELECT)["rows"][1]["basis"],
                         [dict(id="f", rev=2), dict(id="copy", rev=4)])
        test.assertEqual(reopened.query(dict(op="audit")), dict(rev=4, ok=True))
    rolled = rollback(work / "rollback.db", wheel)
    external = other_client(work / "other.db", wheel)
    print(json.dumps(dict(version=core.__version__, batch_len=len(commands), cursor=external["stale_cursor"],
                          rollbacks=rolled["sql_calls"]["rollback"])))


if __name__ == "__main__":
    if "--probe" in sys.argv:
        with tempfile.TemporaryDirectory() as folder:
            probe(Path(folder))
    else:
        unittest.main()
