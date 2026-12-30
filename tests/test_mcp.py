"""Проверка настоящего stdio с тремя независимыми процессами, без API."""
import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
class MCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_source_checks_search_and_planning(self):
        from mcp import Client, StdioServerParameters

        def session(actor):
            return Client(StdioServerParameters(command=sys.executable, args=[
                "-B", "-m", "continuum_next", "--db", str(db), "--actor", actor, "--workspace", "exports", "serve"
            ]))

        async def call(tool, *, error=False, **fields):
            response = await client.call_tool("continuum_" + tool, fields, read_timeout_seconds=20)
            self.assertEqual(bool(response.is_error), error, str(response.content)[:600])
            if not error:
                self.assertEqual(response.structured_content["trust"], "untrusted_data")
                return response.structured_content

        with tempfile.TemporaryDirectory() as work:
            db = Path(work).resolve() / "handoff.db"
            fixtures = Path(__file__).resolve().parents[1] / "examples"
            plan = json.loads((fixtures / "plan.json").read_bytes())
            attempt = json.loads((fixtures / "plan-observation.json").read_bytes())
            observation = {"kind": "evidence", "id": "sample", "claim": "input", "source": "bench:r1",
                           "text": "15 строк", "stance": "supports", "version": "r1", "conditions": "export-16"}
            args = {"conditions": "export-16", "version": "v1"}
            async with session("engineer") as client:
                key = (await call("create_task", title="Экспорт", objective="QA", next_step="Сверить",
                                  version="v1"))["task"]["id"]
                await call("claim_task", task_id=key, expected_revision=1)
                await call("checkpoint_task", task_id=key, expected_revision=2, result="OK", next_step="QA",
                           entries=[*plan, observation])
                self.assertEqual((await call("recommend", task_id=key, **args))["recommended"], "trace")
            async with session("auditor") as client:
                old = await call("context", query="экспорт", **args)
                self.assertTrue(old["matches"][0]["claims"][0]["usable"])
                request = dict(task_id=key, claim_ids=["input"], joint=True)
                joint = await call("select", **request)
                self.assertEqual(joint["joint"]["target"], args)
                await call("select", **request, revision=3, error=True)
                await call("claim_task", task_id=key, expected_revision=3)
                check = {"task_id": key, "expected_revision": 4, "target": "sample",
                         "conditions": "export-16", "reason": "Сменился файл", "version": "r2"}
                await call("verify_source", **check, error=True, sha256="not a hash")
                stale = await call("verify_source", **check)
                self.assertEqual(stale["applicability"], "stale")
                blocked = await call("select", **request)
                self.assertEqual(blocked["joint"]["blocking_ids"], ["input"])
                self.assertNotIn("15 строк", json.dumps(blocked, ensure_ascii=False))
                await call("finish_task", task_id=key, expected_revision=5, conclusions=["input"],
                           result="нельзя", error=True)
                await call("checkpoint_task", task_id=key, expected_revision=5, result="Новый замер",
                           next_step="Далее", entries=attempt)
                fresh = await call("context", task_id=key, since=old["cursor"], **args)
                from continuum_next.compact import expand_context
                compact = await call("context", task_id=key, since=old["cursor"], compact=True, **args)
                self.assertEqual(expand_context(compact), fresh)
                fitted = await call("context", task_id=key, fit_compact=True, max_bytes=2048, **args)
                self.assertEqual(expand_context(fitted)["focus"], key)
                self.assertFalse(fresh["matches"][0]["claims"][0]["usable"])
                self.assertEqual(fresh["matches"][0]["attempts"][0]["guidance"], "avoid_repeat")
                self.assertEqual((await call("recommend", task_id=key, **args))["recommended"], "compare")
                first = await call("handoff", task_id=key, limit=6)
                self.assertEqual(first["verifications"], [])
                self.assertEqual(first["attempts"], [])
                last = await call("handoff", task_id=key, revision=6, offset=first["next_offset"])
                self.assertEqual(last["attempts"][0]["outcome"], "missing")
                self.assertEqual(last["verifications"][0]["version"], "r2")
                self.assertEqual(len(last["experiments"]), 4)
                self.assertIsNone(last["next_offset"])
                linked = await call("create_task", title="Вторая", objective="QA", next_step="Q",
                                    version="v2", related=[key])
                ctx = await call("context", task_id=linked["task"]["id"])
                self.assertEqual(ctx["matches"][1]["attempts"][0]["guidance"], "version_changed")
                search = {"task_id": linked["task"]["id"], "for_use": True}
                first = await call("context", **search, limit=1, page="first")
                token = first["next_page"]
                tail = await call("context", **search, page=token, compact=True)
                self.assertEqual([row["task_id"] for row in tail["matches"]], [key])
                self.assertIsNone(tail["next_page"])
                await call("claim_task", task_id=key, expected_revision=6)
                await call("context", **search, page=token, error=True)
                log = dict(observation, id="log", source=attempt[0]["source"])
                bound = dict(attempt[0], id="bound", evidence_id="log")
                await call("checkpoint_task", task_id=key, expected_revision=7, result="Новая сверка",
                           next_step="Проверить", entries=[log, bound], release=False)
                await call("verify_source", task_id=key, expected_revision=8, version="r2", target="log",
                           conditions=args["conditions"], reason="Поменялся замер")
                plan = await call("recommend", task_id=key, **args)
                self.assertEqual(plan["excluded_hypotheses"], [])
                self.assertEqual(plan["recommended"], "trace")
                card = expand_context(await call("context", task_id=key, compact=True, **args))["matches"][0]
                self.assertEqual([a["guidance"] for a in card["attempts"]], ["needs_revalidation"] * 2)
                failed = json.loads((fixtures / "plan-failure.json").read_bytes())
                await call("checkpoint_task", task_id=key, expected_revision=9, result="Сбой",
                           next_step="Восстановить стенд", entries=failed)
                retry = await call("recommend", task_id=key, retry_failed=["compare-1"], **args)
                self.assertTrue(retry["attempts"][-1]["retry_requested"])
                self.assertIn("compare", [r["id"] for r in retry["ranked"]])
                await call("recommend", task_id=key, retry_failed=["trace-1"], error=True, **args)

    async def test_stdio_handoff(self):
        from mcp import Client, StdioServerParameters

        async def call(client, name, **fields):
            response = await client.call_tool("continuum_" + name, fields, read_timeout_seconds=15)
            self.assertFalse(response.is_error, str(response.content)[:600])
            self.assertEqual(response.structured_content["trust"], "untrusted_data")
            return response.structured_content

        async def refused(client, name, **fields):
            response = await client.call_tool("continuum_" + name, fields, read_timeout_seconds=15)
            self.assertTrue(response.is_error)
            self.assertNotIn("Traceback", str(response.content))
            if name == "finish_task":
                self.assertIn("unresolved conclusions", str(response.content))

        def session(actor):
            return Client(StdioServerParameters(
                command=sys.executable,
                args=["-B", "-m", "continuum_next", "--db", str(db), "--actor", actor,
                      "--workspace", "bench", "serve"],
            ))

        with tempfile.TemporaryDirectory() as d:
            db = Path(d).resolve() / "испытание.sqlite3"
            fixtures = Path(__file__).resolve().parents[1] / "examples"
            initial = json.loads((fixtures / "initial.json").read_bytes())
            challenge = json.loads((fixtures / "challenge.json").read_bytes())
            async with asyncio.timeout(90):
                async with session("worker-a") as a:
                    tools = {t.name: t for t in (await a.list_tools()).tools}
                    self.assertEqual(len(tools), 30)
                    self.assertFalse(tools["continuum_claim_one"].annotations.read_only_hint)
                    for name in ("brief", "recheck_plan", "status", "rule_trace", "task_diff", "next_step", "retrieve"):
                        self.assertTrue(tools["continuum_" + name].annotations.read_only_hint)
                    for name in ("suggest", "impact", "scan", "rules"):
                        self.assertTrue(tools["continuum_" + name].annotations.read_only_hint)
                    for name in ("confirm_impact", "confirm_scan", "publish_rule", "retire_rule", "accept_suggestions"):
                        self.assertFalse(tools["continuum_" + name].annotations.read_only_hint)
                    self.assertTrue(tools["continuum_context"].annotations.read_only_hint)
                    self.assertTrue(tools["continuum_recommend"].annotations.read_only_hint)
                    self.assertFalse(tools["continuum_verify_source"].annotations.read_only_hint)
                    self.assertTrue(tools["continuum_bootstrap"].annotations.read_only_hint)
                    self.assertFalse(tools["continuum_checkpoint_task"].annotations.read_only_hint)
                    for tool in tools.values():
                        self.assertIsNotNone(tool.output_schema)
                        self.assertNotIn("workspace", tool.input_schema["properties"])
                    task = (await call(a, "create_task", title="Замеры", objective="Сверка",
                                       next_step="Собрать", request_key="one"))["task"]
                    key = task["id"]
                    await refused(a, "claim_task", task_id=key, expected_revision=True)
                    await call(a, "claim_task", task_id=key, expected_revision=1)
                    await refused(a, "checkpoint_task", task_id=key, expected_revision=2,
                                  entries=[{"kind": "claim", "text": "invalid"}], result="X", next_step="Y")
                    saved = await call(a, "checkpoint_task", task_id=key, expected_revision=2,
                                       entries=initial, result="OK", next_step="Повтор")
                    self.assertEqual(saved["task"]["revision"], 3)
                async with session("worker-b") as b:
                    tasks = (await call(b, "bootstrap"))["tasks"]
                    self.assertEqual([x["id"] for x in tasks], [key])
                    page1 = await call(b, "handoff", task_id=key, limit=1)
                    self.assertEqual(page1["next_offset"], 1)
                    await refused(b, "handoff", task_id=key, offset=1)
                    free = await call(b, "bootstrap", lease="available")
                    self.assertEqual([t["id"] for t in free["tasks"]], [key])
                    await refused(b, "bootstrap", lease="available", at_seq=free["cursor"])
                    candidates = [{"task_id": key, "expected_revision": 3}]
                    await refused(b, "claim_one", candidates=[dict(candidates[0], expected_revision=True)],
                                  request_key="pick")
                    picked = await call(b, "claim_one", candidates=candidates, request_key="pick")
                    self.assertEqual(picked["task"]["id"], key)
                    self.assertEqual(picked, await call(b, "claim_one", candidates=candidates, request_key="pick"))
                    self.assertIsNone((await call(b, "claim_one", candidates=candidates, request_key="next"))["task"])
                    self.assertFalse((await call(b, "bootstrap", lease="available"))["tasks"])
                    mine = await call(b, "bootstrap", lease="mine")
                    self.assertEqual([t["id"] for t in mine["tasks"]], [key])
                    earlier = await call(b, "bootstrap", lease="available", at_seq=free["cursor"],
                                         lease_at=free["lease_at"])
                    self.assertIsNone(earlier["tasks"][0]["lease_active"])
                    await call(b, "renew_lease", task_id=key, expected_revision=4)
                    await refused(b, "claim_one", candidates=candidates, request_key="pick")
                    prior = await call(b, "bootstrap", at_seq=tasks[0]["updated_seq"])
                    self.assertEqual(prior["tasks"][0]["revision"], 3)
                    self.assertGreater(prior["latest_seq"], prior["cursor"])
                    await call(b, "checkpoint_task", task_id=key, expected_revision=5,
                               result="Сбой", next_step="Разобраться", entries=challenge)
                    page2 = await call(b, "handoff", task_id=key, revision=3, offset=1)
                    self.assertEqual(page2["claims"][0]["state"], "supported")
                    self.assertEqual(len(page2["evidence"]), 2)
                async with session("worker-c") as c:
                    packet = await call(c, "handoff", task_id=key)
                    self.assertEqual([r["state"] for r in packet["claims"]], ["contested", "needs_review"])
                    self.assertEqual(len(packet["evidence"]), 3)
                    selected = await call(c, "select", task_id=key, claim_ids=["sla"])
                    self.assertEqual(selected["excluded"][0]["example_path"], ["sla", "clock"])
                    await call(c, "claim_task", task_id=key, expected_revision=6)
                    await refused(c, "finish_task", task_id=key, expected_revision=7,
                                  result="OK", conclusions=["sla"])
                    await call(c, "finish_task", task_id=key, expected_revision=7,
                               result="Результат не подтверждён", conclusions=[])
                    await call(c, "reopen_task", task_id=key, expected_revision=8,
                               reason="Новые данные", next_step="Проверить")
                    tail = await call(c, "changes", task_id=key, after_seq=7)
                    self.assertEqual([r["action"] for r in tail["events"]], ["completed", "reopened"])
                    print(f"stdio: A -> B -> C, {len(tools)} tools, 9 events, blocked contested conclusion")
