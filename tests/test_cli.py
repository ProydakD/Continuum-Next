from pathlib import Path
import json
import subprocess
import sys
import tempfile
import tomllib
import unittest


class CLI(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.db = self.root / "Контекст #1.sqlite3"

    def run_cli(self, *args, actor=None, status=0, plain=False):
        cmd = [sys.executable, "-B", "-m", "continuum_next", "--db", str(self.db)]
        if actor is not None:
            cmd.extend(["--actor", actor])
        if not plain:
            cmd.append("--json")
        result = subprocess.run(cmd + list(args), capture_output=True, encoding="utf-8", timeout=15)
        self.assertEqual(result.returncode, status, result.stderr)
        if status:
            self.assertNotIn("Traceback", result.stderr)
            return result.stderr
        self.assertEqual(result.stderr, "")
        return result.stdout if plain else json.loads(result.stdout)

    def test_history_cursor_with_concurrent_append(self):
        from continuum_next import Store

        store = Store(self.db)
        for name in "AB":
            store.create_task(name, "Check", "Go")
        page = self.run_cli("history", "--limit", "1")
        self.assertEqual((page["cursor"], page["latest_seq"], page["next_seq"]), (2, 2, 1))
        store.create_task("C", "Check", "Go")
        tail = self.run_cli("history", "--after", str(page["next_seq"]), "--at-seq", str(page["cursor"]))
        self.assertEqual([event["seq"] for event in tail["events"]], [2])
        self.assertEqual((tail["cursor"], tail["latest_seq"]), (2, 3))

    def test_lease_queue_and_pagination_hint(self):
        from continuum_next import Store

        store = Store(self.db, actor="tester")
        first, second, third = [store.create_task(name, "Check", "Go")["id"] for name in "ABC"]
        store.claim_task(third, expected_revision=1)
        self.assertIn("--actor", self.run_cli("list", "--lease", "mine", status=2))
        mine = self.run_cli("list", "--lease", "mine", actor="tester")
        self.assertEqual([task["id"] for task in mine["tasks"]], [third])
        args = ["list", "--lease", "available", "--limit", "1"]
        page = self.run_cli(*args)
        self.assertEqual(page["tasks"][0]["id"], second)
        self.assertIn("--lease available --lease-at", self.run_cli(*args, plain=True))
        tail = self.run_cli(*args, "--lease-at", str(page["lease_at"]), "--at-seq", str(page["cursor"]),
                            "--before", str(page["before_seq"]))
        self.assertEqual([task["id"] for task in tail["tasks"]], [first])
        self.assertIsNone(tail["before_seq"])

    def test_empty_entries_argument_does_not_release_or_finish(self):
        key = self.run_cli("new", "QA", "--objective", "check", "--next", "act")["id"]
        self.run_cli("claim", key, "--rev", "1", actor="writer")
        before = self.run_cli("audit")
        for cmd, extra in (("save", ["--next", "verify"]), ("finish", [])):
            error = self.run_cli(cmd, key, "--rev", "2", "--result", "reported", *extra,
                                 "--entries", "", actor="writer", status=2)
            self.assertIn("--entries", error)
            self.assertEqual(self.run_cli("audit"), before)
            self.assertEqual(self.run_cli("show", key)["task"]["lease_owner"], "writer")
        self.assertEqual(self.run_cli("finish", key, "--rev", "2", "--result", "note",
                                      actor="writer")["status"], "done")

    def test_persistent_session_and_artifact_verification(self):
        first = self.run_cli("new", "Замеры", "--objective", "Оценить SLA", "--next", "Сверить")
        key = first["id"]
        self.run_cli("claim", key, "--rev", "1", status=2)
        self.run_cli("claim", key, "--rev", "1", actor="A")
        ambiguous = self.root / "ambiguous.json"
        ambiguous.write_text('[{"kind":"claim","id":"a","text":"old","text":"new"}]', encoding="utf-8")
        error = self.run_cli("save", key, "--rev", "2", "--entries", str(ambiguous),
                             "--result", "x", "--next", "y", actor="A", status=2)
        self.assertIn("повторяющиеся поля", error)
        f = self.root / "Серия опытов.txt"
        f.write_text("139 ms\n", encoding="utf-8")
        saved = self.run_cli("save", key, "--rev", "2", "--entries", "examples/initial.json",
                             "--attach", f"sample={f}", "--result", "139 мс", "--next", "Повтор", actor="A")
        self.assertEqual(saved["status"], "open")
        self.assertTrue(self.run_cli("check-file", key, "sample", str(f))["bytes_match"])
        f.write_text("190 ms\n", encoding="utf-8")
        self.assertIn("SHA-256", self.run_cli("check-file", key, "sample", str(f), status=2))
        self.run_cli("claim", key, "--rev", "2", actor="B", status=3)
        self.run_cli("claim", key, "--rev", "3", actor="B")
        self.run_cli("save", key, "--rev", "4", "--entries", "examples/challenge.json",
                     "--result", "Расхождение", "--next", "Исправить", actor="B")
        current = self.run_cli("show", key, plain=True)
        self.assertIn("needs_review", current)
        self.assertIn("Расхождение", current)
        self.assertEqual(self.run_cli("list", "--query", "СИНХРОНИЗИРОВАНЫ")["tasks"][0]["id"], key)
        self.assertFalse(self.run_cli("list", "--query", "missing")["tasks"])
        historical = self.run_cli("list", "--at-seq", "3")
        self.assertEqual(historical["tasks"][0]["revision"], 3)
        self.assertEqual(historical["latest_seq"], 5)
        self.assertEqual(len(self.run_cli("select", key, "sla", "--at", "3")["included"]), 1)
        self.assertEqual(len(self.run_cli("select", key, "sla")["excluded"]), 1)
        self.assertEqual(self.run_cli("audit")["events"], 5)

    def test_demo_and_local_config_are_non_destructive(self):
        demo = self.run_cli("demo")
        self.assertEqual(demo["before"], {"clock": "supported", "sla": "supported"})
        self.assertFalse(self.db.exists())
        text = self.run_cli("mcp-config", plain=True)
        config = tomllib.loads(text)["mcp_servers"]["continuum_next"]
        self.assertIn(str(self.db), config["args"])
        self.assertNotIn(".env", text)
        self.assertTrue(Path(config["command"]).is_file())
        self.run_cli("list", status=2)
        self.assertFalse(self.db.exists())
        self.run_cli("demo", "--save-as", str(self.db))
        self.run_cli("demo", "--save-as", str(self.db), status=2)
        self.assertEqual(self.run_cli("audit")["tasks"], 1)

    def test_export_demo_and_recorded_mismatch(self):
        task = self.run_cli("demo", "--scenario", "export", "--save-as", str(self.db))["task"]
        key = task["id"]
        self.assertEqual(task["status"], "open")
        self.assertEqual(self.run_cli("select", key, "match")["excluded"][0]["reason"], "stale")
        blocked = self.run_cli("select", key, "count", "format", "--joint")
        self.assertFalse(blocked["joint"]["usable"])
        self.assertEqual(blocked["included"], [])
        self.run_cli("select", key, "count", "--joint", "--at", "5", status=2)
        file = self.root / "вход.csv"
        file.write_bytes(b"items\n17\n")
        check = ["check-file", key, "sample", str(file), "--record", "--conditions", "local"]
        self.run_cli(*check, "--rev", "7", status=2)
        self.run_cli(*check, "--at", "5", "--rev", "7", actor="C", status=2)
        self.run_cli(*check, "--rev", "7", actor="C", status=3)
        self.run_cli("claim", key, "--rev", "7", actor="C")
        cmd = [sys.executable, "-B", "-m", "continuum_next", "--db", str(self.db), "--json", "--actor", "C",
               *check, "--rev", "8"]
        changed = subprocess.run(cmd, encoding="utf-8", capture_output=True, timeout=15)
        self.assertEqual((changed.returncode, changed.stderr), (2, ""))
        row = json.loads(changed.stdout)
        self.assertEqual((row["recorded"], row["bytes_match"], row["revision"]), (True, False, 9))
        self.run_cli(*check, "--rev", "8", actor="C", status=3)
        file.write_bytes(b"items\n16\n")
        self.assertEqual(self.run_cli(*check, "--rev", "9", actor="C")["applicability"], "verified")
        verified = self.run_cli("select", key, "count", "--joint")
        self.assertEqual(verified["joint"]["target"], {"version": "v1", "conditions": "local"})
        self.assertEqual(verified["included"][0]["evidence"][0]["id"], "sample")
        self.assertEqual(self.run_cli("finish", key, "--rev", "10", "--result", "OK", "--conclusion", "match",
                                      actor="C")["status"], "done")

    def test_context_planning_and_versioned_links(self):
        a = self.run_cli("new", "Отчёт", "--objective", "Строки", "--next", "A", "--version", "v1")["id"]
        self.run_cli("claim", a, "--rev", "1", actor="A")
        self.run_cli("save", a, "--rev", "2", "--result", "Планы", "--next", "Выбрать",
                     "--entries", "examples/plan.json", actor="A")
        request = ["recommend", a, "--version", "v1", "--conditions", "export-16"]
        self.assertIn("Первый выбор: trace", self.run_cli(*request, plain=True))
        self.assertEqual(self.run_cli(*request, "--max-seconds", "5")["recommended"], None)
        b = self.run_cli("new", "Миграция", "--objective", "Задача", "--next", "B",
                         "--version", "v2", "--related", a)["id"]
        query = ["context", "--task", b]
        self.assertIn("version_different", self.run_cli(*query, plain=True))
        from continuum_next.compact import expand_context
        self.assertEqual(expand_context(self.run_cli(*query, "--compact")), self.run_cli(*query))
        fitted = self.run_cli(*query, "--fit-compact", "--max-bytes", "2048", plain=True)
        self.assertLessEqual(len(fitted.strip().encode()), 2048)
        self.assertEqual(expand_context(json.loads(fitted))["focus"], b)
        first = self.run_cli(*query, "--page", "first", "--limit", "1")
        token = first["next_page"]
        self.assertIn("--page " + token, self.run_cli(*query, "--limit", "1", "--page", "first", plain=True))
        tail = self.run_cli(*query, "--page", token, "--fit-compact", "--max-bytes", "4096")
        self.assertIsNone(tail["next_page"])
        self.assertEqual([card["task_id"] for card in tail["matches"]], [a])
        self.run_cli(*query, "--page", token, "--for-use", status=2)
        self.run_cli("context", status=2)
        for rev, name in [(3, "plan-observation"), (5, "plan-failure")]:
            self.run_cli("claim", a, "--rev", str(rev), actor="A")
            self.run_cli("save", a, "--rev", str(rev + 1), "--result", "Опыт", "--next", "Выбрать",
                         "--entries", f"examples/{name}.json", actor="A")
        text = self.run_cli(*request, "--retry-failed", "compare-1", plain=True)
        self.assertIn("Первый выбор: compare", text)
        self.assertIn("Запись не изменена", text)
        self.assertEqual(self.run_cli(*request)["recommended"], "replay")
        analysis = self.run_cli(*request, "--compare-history")
        self.assertEqual(analysis["history_effect"]["without_attempts"], "trace")
        self.assertTrue(analysis["history_effect"]["choice_changed"])
        self.assertIn("compare", analysis["history_effect"]["skipped_as_repeat"])
        self.assertIn("Одна проверка:", self.run_cli(*request, "--objective", "one_probe", plain=True))
        self.run_cli(*request, "--retry-failed", "trace-1", status=2)

    def test_html_report_is_pinned_and_never_overwrites(self):
        key = self.run_cli("demo", "--scenario", "export", "--save-as", str(self.db))["task"]["id"]
        path = self.root / "Отчёт.html"
        result = self.run_cli("report", key, str(path), "--at", "5")
        self.assertEqual(result["revision"], 5)
        before = path.read_bytes()
        self.assertIn("Сверка экспорта", before.decode())
        self.run_cli("report", key, str(path), status=2)
        self.run_cli("report", key, str(self.root / "wrong.py"), status=2)
        self.assertEqual(path.read_bytes(), before)
