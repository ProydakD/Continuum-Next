"""Старт из разных каталогов через настоящий stdio; сервер не получает путей через tool/call."""
import importlib.util
from pathlib import Path
import shutil
import sys
import tempfile
import unittest


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
class GlobalMCP(unittest.IsolatedAsyncioTestCase):
    def session(self, cwd, home):
        from mcp import Client, StdioServerParameters

        # В тесте пакет берётся из checkout, а не из cwd исследуемого проекта.
        params = StdioServerParameters(command=sys.executable, cwd=cwd,
                                       args=["-B", "-P", "-m", "continuum_next", "--auto", "--home",
                                             str(home), "serve"],
                                       env={"PYTHONPATH": str(Path(__file__).resolve().parents[1]),
                                            "PYTHONUTF8": "1"})
        return Client(params, mode="legacy", read_timeout_seconds=45)

    @unittest.skipUnless(shutil.which("git"), "requires git")
    async def test_checkpoint_origin_fits_with_a_large_attempt_on_the_second_page(self):
        from continuum_next.ledger import canonical
        from continuum_next.memory import ProjectStore
        from continuum_next.projects import resolve_project
        from test_global_memory import git

        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            main, linked, home = root / "main", root / "linked", root / "profile"
            main.mkdir()
            git(main, "init", "-q")
            git(main, "commit", "-qm", "Initial", "--allow-empty")
            git(main, "worktree", "add", "-q", "--detach", str(linked))
            store = ProjectStore(resolve_project(main, home), actor="developer")
            key = store.create_task("Continuity", "edit", "test", store.scope)["id"]
            store.claim_task(key, store.scope, expected_revision=1)
            # Заголовок короче 12 КиБ, но с попыткой и местом записи он превышает 24 КиБ.
            result = "📝" * 2370
            attempt = dict(kind="attempt", id="trial", version="v1", conditions="local", cost=0, seconds=5,
                           text="📝" * 1500, result="📝" * 1500, status="failed", hypotheses=["issue"],
                           source="tests/", retry_when="📝" * 500)
            saved = store.checkpoint_task(key, "test", result, store.scope, expected_revision=2,
                                          entries=[dict(kind="claim", id="issue", text="broken export"), attempt])
            async with self.session(linked, home) as client:
                async def read(**fields):
                    response = await client.call_tool("continuum_handoff", dict(task_id=key, **fields))
                    self.assertFalse(response.is_error, str(response.content)[:200])
                    self.assertLessEqual(len(canonical(response.structured_content).encode()), 24576)
                    return response.structured_content

                first = await read()
                self.assertTrue(first["task"]["checkpoint_origin"]["checkout_changed"])
                self.assertEqual(first["next_offset"], 1)
                last = await read(revision=3, offset=first["next_offset"])
                self.assertIsNone(last["next_offset"])
                self.assertTrue(last["metadata_omitted"])
                self.assertEqual(last["task"]["checkpoint_origin"], saved["checkpoint_origin"])
                self.assertEqual(last["attempts"], store.handoff(key, store.scope, revision=3)["attempts"])
                self.assertEqual((await read(revision=3, metadata_field="result"))["value"], result)

    async def test_real_sessions_without_mempalace(self):
        async def call(tool, *, error=False, **fields):
            response = await client.call_tool("continuum_" + tool, fields)
            self.assertEqual(bool(response.is_error), error, tool)
            if error:
                self.assertNotIn("Traceback", str(response.content))
                return
            result = response.structured_content
            self.assertEqual(result["trust"], "untrusted_data")
            return result

        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            project = root / "первый" / "client"
            sub = project / "src"
            other = root / "второй" / "client"
            sub.mkdir(parents=True)
            other.mkdir(parents=True)
            (project / "package.json").write_text("{}", encoding="utf-8")
            home = root / "private"
            fact = {"title": "Shipment", "text": "Расчёт в целых днях", "conditions": "CI",
                    "source": "tests/shipping", "version": "v1", "observation": "Один день: 12:00 → 12:01"}
            async with self.session(sub, home) as client:
                tools = {t.name: t for t in (await client.list_tools()).tools}
                for name in ("project", "recall", "retrieve", "remember", "archive_projects", "archive_search", "archive_show"):
                    tool = tools["continuum_" + name]
                    self.assertEqual(tool.annotations.read_only_hint, name != "remember")
                    self.assertFalse(tool.annotations.destructive_hint)
                    self.assertFalse(tool.annotations.open_world_hint)
                    self.assertFalse({"path", "db", "cwd", "workspace", "home"} & tool.input_schema["properties"].keys())
                self.assertEqual(len(tools), 38)
                for name in ("continuum_correct_note", "continuum_withdraw_note"):
                    tool = tools[name]
                    self.assertFalse(tool.annotations.read_only_hint)
                    self.assertTrue(tool.annotations.destructive_hint)
                    self.assertTrue(tool.annotations.idempotent_hint)
                    self.assertFalse(tool.annotations.open_world_hint)
                info = await call("project")
                self.assertFalse(info["initialized"])
                self.assertEqual((await call("status"))["events"], 0)
                self.assertEqual((await call("archive_projects"))["projects"], [])
                self.assertFalse(home.exists())
                await call("archive_search", wing="other", query="Shipment", error=True)
                await call("remember", title="x", text="password=" + "synthetic", error=True)
                await call("recall", query="Shipment", limit=True, error=True)
                await call("remember", title="x", text="y", observation="without source", error=True)
                saved = await call("remember", **fact)
                self.assertTrue(saved["created"])
                self.assertEqual(saved["recorded_state"], "supported")
                task = (await call("create_task", title="Лимит", objective="Проверить", next_step="Тест"))["task"]
                tid = task["id"]
                await call("claim_task", task_id=tid, expected_revision=1)
                await call("checkpoint_task", task_id=tid, expected_revision=2, result="OK", next_step="Повтор")
            async with self.session(project, home) as client:
                self.assertEqual((await call("project"))["workspace"], info["workspace"])
                self.assertFalse((await call("remember", **fact))["created"])
                claim = (await call("recall", query="Shipment"))["current"]["matches"][0]["claims"][0]
                self.assertEqual((claim["action"], claim["text"]), ("use", fact["text"]))
                fix = {**fact, "task_id": saved["task_id"], "expected_revision": saved["revision"],
                       "reason": "Уточнение границы", "text": "Расчёт в начатых сутках"}
                await call("correct_note", **{**fix, "expected_revision": True}, error=True)
                corrected = await call("correct_note", **fix)
                self.assertTrue((await call("correct_note", **fix))["repeated"])
                await call("correct_note", **{**fix, "text": "Иная правка"}, error=True)
                new, old = (await call("recall", query="Shipment"))["current"]["matches"]
                self.assertEqual((new["task_id"], new["claims"][0]["text"]), (corrected["task_id"], fix["text"]))
                self.assertEqual((old["superseded_by"], old["claims"][0]["action"]), (new["task_id"], "exclude"))
                self.assertNotIn(fact["text"], str(old))
                withdrawal = dict(task_id=new["task_id"], expected_revision=new["revision"], reason="Другой стенд")
                await call("withdraw_note", **{**withdrawal, "expected_revision": True}, error=True)
                self.assertFalse((await call("withdraw_note", **withdrawal))["repeated"])
                self.assertTrue((await call("withdraw_note", **withdrawal))["repeated"])
                cards = (await call("recall", query="Shipment"))["current"]["matches"]
                self.assertEqual([card["claims"][0]["action"] for card in cards], ["exclude", "exclude"])
                self.assertEqual((await call("bootstrap"))["tasks"][0]["id"], tid)
                await call("claim_task", task_id=tid, expected_revision=2, error=True)
                await call("claim_task", task_id=tid, expected_revision=3)
                await call("finish_task", task_id=tid, expected_revision=4, result="Готово", conclusions=[])
            async with self.session(other, home) as client:
                self.assertNotEqual((await call("project"))["workspace"], info["workspace"])
                self.assertEqual((await call("recall", query="Shipment"))["current"]["matches"], [])
                await call("handoff", task_id=saved["task_id"], error=True)
                await call("handoff", task_id=tid, error=True)
                self.assertFalse((await call("project"))["initialized"])
            self.assertEqual(len(list((home / "projects").glob("*.sqlite3"))), 1)
            self.assertFalse((project / ".continuum-next").exists())
