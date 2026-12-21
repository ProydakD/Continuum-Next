import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from continuum_next import IntegrityError, Store, cli, search_index


class ProjectCLI(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.db = self.root / "Контекст #2.db"

    def run_cli(self, *args, status=0, plain=False):
        stdout, stderr = StringIO(), StringIO()
        inputs = ["--db", str(self.db), *([] if plain else ["--json"]), *map(str, args)]
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = cli.main(inputs)
        self.assertEqual(code, status, stderr.getvalue())
        if status:
            self.assertNotIn("Traceback", stderr.getvalue())
            return stderr.getvalue()
        self.assertFalse(stderr.getvalue())
        return stdout.getvalue() if plain else json.loads(stdout.getvalue())

    def test_demo_upgrade_and_stepwise_impact(self):
        demo = self.run_cli("demo", "--scenario", "impact", "--save-as", self.db)
        self.assertEqual((demo["affected_tasks"], demo["previous_supported"]), (10, 11))
        self.assertEqual(self.run_cli("audit"), demo["audit"])
        self.assertEqual(self.run_cli("reindex")["tasks"], 11)
        query = ["context", "--task", demo["task_id"]]
        self.assertEqual(self.run_cli(*query), self.run_cli(*query, "--full-scan"))
        safe = self.run_cli(*query, "--for-use")
        self.assertTrue(safe["for_use"])
        self.assertTrue(all(c["action"] == "recheck" and "text" not in c for c in safe["matches"][0]["claims"]))
        self.assertIn("не принимать", self.run_cli(*query, "--for-use", plain=True))
        path = self.root / "снимок.sqlite3"
        self.assertEqual(self.run_cli("upgrade", path)["verified"], [demo["audit"]])
        self.assertEqual(Store(path).audit(), demo["audit"])
        self.run_cli("upgrade", path, status=2)
        source = self.root / "users.json"
        source.write_text("changed")
        watch = self.root / "operator.json"
        watch.write_text(json.dumps({"workspace": "lab", "sources": [
            dict(kind="file", path=source.name, source="api:users", conditions="local")]}))
        cfg = self.run_cli("--watch", watch, "--encoder-dir", path.parent, "mcp-config")
        self.assertIn(str(watch), cfg["args"])
        self.assertIn(str(path.parent), cfg["args"])
        self.assertIn("Предпросмотр", self.run_cli("--watch", watch, "scan", plain=True))
        self.assertIn("Предпросмотр", self.run_cli("--watch", watch, "show", demo["control_id"], plain=True))
        self.assertEqual(self.run_cli("--watch", watch, "scan")["affected_tasks"], 1)
        cmd = ["impact", "api:users", "--conditions", "local", "--reason", "Новый контракт",
               "--sha256", sha256(source.read_bytes()).hexdigest()]
        result = self.run_cli(*cmd)
        self.assertIn("client → schema", self.run_cli(*cmd, plain=True))
        self.run_cli(*cmd, "--confirm", result["digest"], status=2)
        args = ["--actor", "auditor", *cmd, "--confirm", result["digest"]]
        self.assertEqual(self.run_cli(*args)["status"], "applied")
        self.assertEqual(self.run_cli(*args)["status"], "repeated")
        self.assertEqual(self.run_cli("history", "--after", "43")["events"][0]["action"], "source_reviewed")

    def test_cli_rules_and_custom_aliases(self):
        args = ["publish-rule", "data.backup", "--kind", "constraint", "--scope", "billing", "--text",
                "Сохранять зеркало", "--source", "ADR-9", "--version", "v2", "--reason", "Восстановление",
                "--conditions", "local", "--rev", "0"]
        self.run_cli(*args, status=2)
        created = self.run_cli("--actor", "pilot", *args)
        self.assertEqual(self.run_cli("rules", "--scope", "billing")["rules"], [created])
        self.assertIn("Правило data.backup", self.run_cli("context", "зеркало", plain=True))
        concepts = self.root / "concepts.json"
        concepts.write_text(json.dumps([["зеркало", "replica"]]))
        hit = self.run_cli("context", "replica", "--concepts", concepts)["matches"]
        self.assertEqual(hit[0]["task_id"], created["id"])
        self.run_cli("--actor", "pilot", "retire-rule", "data.backup", "--rev", "1", "--reason", "Заменено")
        self.assertEqual(self.run_cli("rules")["rules"], [])
        self.assertEqual(len(self.run_cli("rules", "data.backup", "--history")["events"]), 2)

    def test_checking_an_old_copy_cannot_override_live_watch(self):
        old, live, watch = (self.root / name for name in ("copy.json", "live.json", "watch.json"))
        old.write_bytes(b"old")
        live.write_bytes(b"new")
        watch.write_text(json.dumps({"workspace": "lab", "sources": [
            dict(kind="file", path=live.name, source="api", conditions="test")]}))
        store = Store(self.db, actor="pilot")
        key = store.create_task("Тест", "Сверка", "Далее")["id"]
        store.claim_task(key, expected_revision=1)
        store.checkpoint_task(key, "Повторить", "Данные", expected_revision=2, release=False, entries=[
            dict(kind="claim", id="c", text="Контракт"),
            dict(kind="evidence", id="e", text="Пример", claim="c", source="api", conditions="test",
                 sha256=sha256(old.read_bytes()).hexdigest(), stance="supports")])
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = cli.main(["--db", str(self.db), "--watch", str(watch), "--actor", "pilot", "--json",
                             "check-file", key, "e", str(old), "--record", "--rev", "3", "--conditions", "test"])
        self.assertEqual((code, stderr.getvalue()), (2, ""))
        result = json.loads(stdout.getvalue())
        self.assertEqual((result["bytes_match"], result["recorded_applicability"], result["applicability"]),
                         (True, "matched", "stale"))
        self.assertTrue(result["watch"]["pending"])
        self.assertEqual(result["current_revision"], 4)

    def test_read_and_upgrade_never_initialize_an_empty_source(self):
        target = self.root / "not-a-backup.sqlite3"
        self.db.touch()
        for empty_sqlite in (False, True):
            if empty_sqlite:
                with closing(sqlite3.connect(self.db)) as conn:
                    conn.execute("VACUUM")
            before = self.db.read_bytes()
            for args in (("list",), ("audit",), ("backup", target), ("upgrade", target)):
                self.assertIn("not a Continuum", self.run_cli(*args, status=2))
                self.assertEqual(self.db.read_bytes(), before)
                self.assertFalse(target.exists())

    def test_v1_idempotent_request_does_not_upgrade_until_first_write(self):
        shutil.copyfile(Path(__file__).resolve().parents[1] / "stock_audit/research/work.sqlite3", self.db)
        before = self.db.read_bytes()
        with closing(sqlite3.connect(self.db)) as conn:
            key, request_key, payload = conn.execute(
                "SELECT task_id, request_key, payload FROM events WHERE action='created' AND request_key IS NOT NULL"
            ).fetchone()
        store = Store(self.db, create=False)
        task = store.create_task(**json.loads(payload), request_key=request_key, workspace="inventory")
        self.assertEqual(task["id"], key)
        self.assertEqual(before, self.db.read_bytes())
        store.create_task("После обновления", "Тест", "Готово", "inventory")
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 2)
        self.assertEqual(store.audit("inventory")["events"], 19)

    def test_real_v1_copy_keeps_all_events_and_source_unchanged(self):
        saved = Path(__file__).resolve().parents[1] / "stock_audit/research/work.sqlite3"
        shutil.copyfile(saved, self.db)
        before = self.db.read_bytes()
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 1)
            events = list(conn.execute("SELECT * FROM events ORDER BY seq"))
        original = Store(self.db)
        audit = original.audit("inventory")
        self.assertEqual(audit["events"], 18)
        original.context("Stock", "inventory")
        target = self.root / "migrated.db"
        result = self.run_cli("upgrade", target)
        self.assertEqual((result["previous_schema"], result["schema"]), (1, 2))
        upgraded = Store(target)
        self.assertEqual(upgraded.audit("inventory"), audit)
        with closing(sqlite3.connect(target)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(list(conn.execute("SELECT * FROM events ORDER BY seq")), events)
            self.assertTrue(search_index.installed(conn))
        self.assertEqual(before, self.db.read_bytes())
        key = upgraded.create_task("После обновления", "Тест", "Готово", "inventory")["id"]
        self.assertEqual(upgraded.context("обновления", "inventory")["matches"][0]["task_id"], key)
        self.assertEqual(before, self.db.read_bytes())
        self.assertEqual(original.audit("inventory"), audit)

    def test_failed_upgrade_leaves_no_visible_target_or_source_changes(self):
        demo = self.run_cli("demo", "--scenario", "impact", "--save-as", self.db)
        target = self.root / "failed.sqlite"
        with patch.object(search_index, "rebuild", side_effect=IntegrityError("disk unavailable")):
            self.assertIn("disk unavailable", self.run_cli("upgrade", target, status=2))
        self.assertFalse(target.exists())
        self.assertEqual(self.run_cli("audit"), demo["audit"])
        with self.assertRaises(PermissionError):
            Store(self.db, scope="lab").upgrade_copy(target)
