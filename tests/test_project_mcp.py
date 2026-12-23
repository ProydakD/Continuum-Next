"""Проверка новых операций через тот же stdio, что получают агенты Codex."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from continuum_next import Store
from continuum_next.ledger import canonical


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
class ProjectMCP(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.db = self.root / "agent.sqlite3"
        self.store = Store(self.db, actor="pilot", scope="demo")

    def connect(self, *args):
        from mcp import Client, StdioServerParameters
        return Client(StdioServerParameters(command=sys.executable, args=[
            "-B", "-m", "continuum_next", "--db", str(self.db), "--workspace", "demo", "--actor", "mcp",
            *args, "serve"]))

    async def call(self, name, *, error=False, **fields):
        response = await self.client.call_tool("continuum_" + name, fields, read_timeout_seconds=20)
        self.assertEqual(bool(response.is_error), error, str(response.content)[:500])
        if error:
            self.assertNotIn("Traceback", str(response.content))
            return None
        obj = response.structured_content
        self.assertEqual(obj["trust"], "untrusted_data")
        self.assertLessEqual(len(canonical(obj).encode()), 24576)
        return obj

    async def test_task_diff_pages_pin_history_not_the_tail(self):
        store = self.store
        key = store.create_task("bulk", "test", "review", "demo")["id"]
        store.claim_task(key, "demo", expected_revision=1)
        entries = []
        for i in range(23):
            entries.extend([dict(kind="claim", id=f"a{i}", text="old", alternatives=["a0"] if i else []),
                            dict(kind="evidence", id=f"p{i}", claim=f"a{i}", source="one",
                                 stance="supports", text="sample")])
        store.checkpoint_task(key, "review", "ok", "demo", expected_revision=2, entries=entries)
        args = dict(task_id=key, from_revision=1, to_revision=3)
        expected = store.task_diff(workspace="demo", **args)
        async with self.connect() as self.client:
            page = await self.call("task_diff", **args)
            self.assertEqual(page["totals"], {"claims": 23, "evidence": 23, "conflicts": 44})
            self.assertEqual(page["digest"], sha256(canonical(expected).encode()).hexdigest())
            self.assertEqual(page["next_offset"], 20)
            await self.call("task_diff", **args, offset=20, error=True)
            pinned = dict(args, offset=20, digest=page["digest"])
            for other in ({"from_revision": 2}, {"review_scope": "project"}, {"offset": 91}):
                await self.call("task_diff", **(pinned | other), error=True)
            store.claim_task(key, "demo", expected_revision=3)
            anchor = store.audit("demo")
            pages = [page]
            for offset in (20, 40, 60, 80):
                self.assertEqual(pages[-1]["next_offset"], offset)
                pages.append(await self.call("task_diff", **dict(pinned, offset=offset)))
            self.assertIsNone(pages[-1]["next_offset"])
            for group in ("claims", "evidence", "conflicts"):
                self.assertEqual([row for part in pages for row in part[group]], expected[group])
            self.assertEqual(anchor, store.audit("demo"))

    async def test_rule_trace_and_status_are_pinned_to_the_workspace(self):
        store = self.store
        previous = {}
        for i in range(22):
            rule = store.publish_rule(f"r{i}", "result", "demo", expected_revision=0, kind="constraint",
                                      scope="app", reason="observed", source="meter", conditions="prod",
                                      version="source-1", project_version="v1", **previous)
            previous = dict(origin_task=rule["id"], origin_evidence="primary")
        before = store.audit("demo")
        args = dict(key="r21", version="v1", conditions="prod", strict=True)
        async with self.connect() as self.client:
            self.assertEqual(await self.call("status"), store.status("demo"))
            head = await self.call("rule_trace", **args)
            self.assertTrue(head["usable_with_origin"])
            self.assertEqual(head["total_steps"], 22)
            query = dict(version="v1", conditions="prod", strict=True, with_origin=True, limit=1)
            listing = await self.call("rules", **query)
            self.assertEqual(listing["rules"][0]["origin_steps"], 22)
            self.assertTrue(listing["rules"][0]["usable_with_origin"])
            self.assertEqual(listing, store.project_rules("demo", **query))
            command = [sys.executable, "-B", "-X", "utf8", "-m", "continuum_next", "--strict", "--json",
                       "--workspace", "demo", "--db", str(self.db), "rules", "--with-origin",
                       "--version", "v1", "--conditions", "prod", "--limit", "1"]
            self.assertEqual(json.loads(subprocess.check_output(command, timeout=20)), listing)
            await self.call("rules", with_origin=True, error=True)
            tail = await self.call("rule_trace", **args, offset=head["next_offset"], digest=head["digest"])
            self.assertEqual(head["steps"] + tail["steps"], store.rule_trace(workspace="demo", **args)["steps"])
            self.assertEqual(before, store.audit("demo"))
            store.retire_rule("r0", "removed", "demo", expected_revision=1)
            await self.call("rule_trace", **args, offset=head["next_offset"], digest=head["digest"], error=True)
            self.assertFalse((await self.call("rule_trace", **args))["usable_with_origin"])
            await self.call("rules", **query, digest=listing["digest"], before_seq=listing["before_seq"], error=True)
            after = (await self.call("rules", **query))["rules"][0]
            self.assertTrue(after["usable"])
            self.assertFalse(after["usable_with_origin"])
            self.assertEqual(after["origin_issue"]["reason"], "retired")

    async def test_one_shared_recheck_spans_pages_without_losing_affected(self):
        key = self.store.create_task("bulk", "test", "review", "demo", version="app")["id"]
        self.store.claim_task(key, "demo", expected_revision=1)
        for block in range(6):
            entries = []
            for i in range(block * 20, block * 20 + 20):
                entries.extend([dict(kind="claim", id=f"a{i}", text="old"),
                                dict(kind="evidence", id=f"p{i}", claim=f"a{i}", source="one", stance="supports",
                                     conditions="prod", text="sample", version="old")])
            self.store.checkpoint_task(key, "more", "ok", "demo", expected_revision=block + 2,
                                       entries=entries, release=False)
        update = dict(reason="drift", conditions="prod", version="new")
        digest = self.store.impact("one", "demo", **update)["digest"]
        self.store.impact("one", "demo", confirm=digest, **update)
        original, = self.store.recheck_plan("demo")["checks"]
        self.assertEqual(original["affected_count"], 120)
        async with self.connect() as self.client:
            args, references = {"max_checks": 1}, []
            while True:
                page = await self.call("recheck_plan", **args)
                self.assertEqual(page["check_count"], 1)
                self.assertEqual(page["bundle"]["would_clear"], 120)
                for chunk in page["checks"]:
                    self.assertEqual(chunk["id"], original["id"])
                    self.assertEqual(chunk["affected_offset"], len(references))
                    self.assertEqual(chunk["affected_count"], 120)
                    references.extend(chunk["affected"])
                if page["next_offset"] is None:
                    break
                args = dict(offset=page["next_offset"], digest=page["digest"], max_checks=1)
            await self.call("recheck_plan", **(args | {"max_checks": 0}), error=True)
            self.assertIn("offset", args)
            self.assertEqual(references, original["affected"])

    async def test_recheck_pagination_includes_unresolved(self):
        key = self.store.create_task("many", "check", "read", "demo")["id"]
        self.store.claim_task(key, "demo", expected_revision=1)
        for block, first in enumerate(range(0, 200, 32)):
            entries = [dict(kind="claim", id=f"h{i}", text="unknown") for i in range(first, min(200, first + 32))]
            self.store.checkpoint_task(key, "more", "ok", "demo", expected_revision=block + 2,
                                       entries=entries, release=False)
        expected = self.store.recheck_plan("demo")
        self.assertEqual(len(expected["unresolved"]), 200)
        async with self.connect() as self.client:
            page = await self.call("recheck_plan")
            digest = page["digest"]
            self.assertEqual(page["totals"], {"checks": 0, "unresolved": 200})
            rows = page["unresolved"].copy()
            await self.call("recheck_plan", offset=page["next_offset"], error=True)
            while page["next_offset"] is not None:
                self.assertEqual(page["next_offset"], len(rows))
                page = await self.call("recheck_plan", offset=page["next_offset"], digest=digest)
                self.assertEqual(page["digest"], digest)
                rows.extend(page["unresolved"])
            self.assertEqual(rows, expected["unresolved"])
            self.store.create_task("new", "check", "read", "demo")
            await self.call("recheck_plan", offset=20, digest=digest, error=True)

    async def test_follow_up_uses_context_review_scope(self):
        scope = "release:dev:" + "1" * 64
        key = self.store.create_task("Meter", "QA", "Check", "demo", version="v1")["id"]
        self.store.claim_task(key, "demo", expected_revision=1)
        self.store.checkpoint_task(key, "check", "done", "demo", expected_revision=2, entries=[
            dict(kind="claim", id="B", text="prior answer"),
            dict(kind="evidence", id="b", text="sample", claim="B", stance="supports",
                 conditions="prod", source="meter", project_version="v2", version="source-1")])
        view = self.store.with_review_scope(scope)
        change = dict(version="source-2", conditions="prod", reason="recalibration")
        preview = view.impact("meter", "demo", **change)
        view.impact("meter", "demo", confirm=preview["digest"], **change)
        async with self.connect() as self.client:
            fields = dict(task_id=key, review_scope=scope)
            ctx = await self.call("context", **fields, for_use=True, version="v2", conditions="prod")
            self.assertEqual(ctx["matches"][0]["claims"][0]["action"], "recheck")
            for pin in ({}, {"revision": 4}):
                packet = await self.call("handoff", **fields, **pin)
                self.assertEqual(packet["claims"][0]["state"], "stale")
                selected = await self.call("select", **fields, **pin, claim_ids=["B"],
                                           version="v2", conditions="prod")
                self.assertEqual(selected["included"], [])
            await self.call("recommend", task_id=key, version="v2", conditions="prod",
                            review_scope="invalid", error=True)
            normal = await self.call("handoff", task_id=key)
            self.assertEqual(normal["claims"][0]["state"], "supported")

    async def test_source_pagination_and_no_paths_from_clients(self):
        for i in range(23):
            self.store.publish_rule(f"orders.{i}", "Проверять количество", "demo", expected_revision=0,
                                    kind="business", scope="orders", reason="Договор поставки", source="api:orders",
                                    conditions="test", version="r1")
        change = dict(source="api:orders", version="r2", conditions="test", reason="Смена типа поля")
        async with self.connect() as self.client:
            await self.call("scan", error=True)
            await self.call("impact", change=change | {"path": "ignored"}, error=True)
            await self.call("impact", change=change, offset=1, error=True)
            report = await self.call("impact", change=change)
            digest = report["digest"]
            self.assertEqual(report["affected_tasks"], 23)
            self.assertTrue(report["next_offset"])
            ids = [row["task_id"] for row in report["tasks"]]
            while report["next_offset"]:
                report = await self.call("impact", change=change, offset=report["next_offset"], digest=digest)
                ids.extend(r["task_id"] for r in report["tasks"])
            self.assertEqual(len(set(ids)), 23)
            self.assertEqual(self.store.audit("demo")["events"], 23)
            await self.call("confirm_impact", change=change, digest="0" * 64, error=True)
            for status in ("applied", "repeated"):
                result = await self.call("confirm_impact", change=change, digest=digest)
                self.assertEqual(result["status"], status)
            self.assertEqual(self.store.audit("demo")["events"], 46)
            lookup = await self.call("rules", scope="orders", limit=3)
            self.assertTrue(all(not rule["current"] for rule in lookup["rules"]))
            self.assertGreater(lookup["before_seq"], 0)

    async def test_accept_only_reviewed_groups_at_the_preview_revision(self):
        rows = [dict(source="ci", conditions="dev", check="export", output="3 passed in 1s"),
                dict(source="ci", conditions="dev", check="import", output="1 failed in 1s")]
        async with self.connect() as self.client:
            task = (await self.call("create_task", title="Orders", objective="QA", next_step="Check"))["task"]
            key = task["id"]
            await self.call("claim_task", task_id=key, expected_revision=1)
            preview = await self.call("suggest", task_id=key, signals=rows)
            request = dict(task_id=key, expected_revision=preview["revision"], digest=preview["digest"],
                           signals=rows, result="Import only", next_step="Inspect", groups=[1])
            for change in ({"groups": []}, {"groups": [True]}, {"groups": [2]}, {"signals": rows[1:]},
                           {"digest": "0" * 64}, {"expected_revision": 1}):
                await self.call("accept_suggestions", error=True, **(request | change))
            self.assertEqual(self.store.audit("demo")["events"], 2)
            answer = await self.call("accept_suggestions", **request)
            self.assertNotIn("candidates", answer)
            self.assertEqual(answer["selected_groups"], [1])
            self.assertEqual(answer["published"], [e["id"] for e in preview["candidates"][1]["entries"]])
            self.assertEqual(answer["task"]["status"], "open")
            packet = await self.call("handoff", task_id=key)
            self.assertEqual([c["test"] for c in packet["claims"]], ["import"])
            await self.call("accept_suggestions", error=True, **request)
            self.assertEqual(self.store.audit("demo")["events"], 3)

    async def test_watched_handoff_suggest_confirm_and_rules(self):
        contract = self.root / "orders.json"
        contract.write_bytes(b"v1")
        config = self.root / "watch.json"
        receipt = self.root / "job.json"
        receipt.write_text(json.dumps({"job": "check_invoice", "environment": "test", "status": "passed",
                                       "kind": "test", "commit": "f" * 40}))
        config.write_text(json.dumps({"workspace": "demo", "sources": [
            {"kind": "file", "source": "schema", "path": contract.name, "conditions": "test"},
            {"kind": "test", "source": "test:invoice", "job": "check_invoice", "conditions": "test",
             "path": receipt.name, "commit": "f" * 40}]}))
        async with self.connect("--watch", str(config)) as self.client:
            task = (await self.call("create_task", title="Авторизация", objective="QA", next_step="Сверить"))["task"]
            key = task["id"]
            await self.call("claim_task", task_id=key, expected_revision=1)
            entries = [dict(kind="claim", id="invoice", text="Контракт", test="check_invoice"),
                       dict(kind="evidence", id="sample", text="Пример", claim="invoice", stance="supports",
                            conditions="test", source="schema", sha256=sha256(b"v1").hexdigest())]
            await self.call("checkpoint_task", task_id=key, expected_revision=2, result="OK", next_step="QA",
                            entries=entries, release=False)
            result = await self.call("suggest", task_id=key)
            self.assertEqual(result["candidates"][0]["claims"], ["invoice"])
            self.assertFalse(result["recorded"])
            original = receipt.read_bytes()
            receipt.write_bytes(original.replace(b"passed", b"failed"))
            await self.call("accept_suggestions", task_id=key, expected_revision=3, digest=result["digest"],
                            groups=[0], result="Stale", next_step="Inspect", error=True)
            receipt.write_bytes(original)
            proposed = await self.call("suggest", task_id=key, signals=[
                dict(source="report", conditions="test", check="check_invoice", output="3 passed in 0.1s")])
            self.assertEqual(proposed["candidates"][0]["type"], "test")
            self.assertEqual(self.store.audit("demo")["events"], 3)
            self.assertEqual((await self.call("context", query="login", semantic=True))["matches"][0]["task_id"], key)
            found = await self.call("context", query="gate", semantic=[["gate", "авторизация"]])
            self.assertEqual(found["matches"][0]["task_id"], key)
            usable = await self.call("context", task_id=key, for_use=True)
            self.assertEqual(usable["matches"][0]["claims"][0]["action"], "use")
            contract.write_bytes(b"v2")
            guarded = await self.call("context", task_id=key, for_use=True)
            self.assertEqual(guarded["matches"][0]["claims"][0]["action"], "recheck")
            self.assertNotIn("Контракт", str(guarded))
            self.assertNotIn("Пример", str(guarded))
            self.assertIn("Контракт", str(await self.call("context", task_id=key)))
            preview = await self.call("scan")
            self.assertEqual(preview["affected_tasks"], 1)
            first = await self.call("handoff", task_id=key, limit=1)
            self.assertEqual(first["claims"][0]["state"], "stale")
            last = await self.call("handoff", task_id=key, offset=1, revision=3, watch_digest=preview["digest"])
            self.assertTrue(last["verifications"][0]["pending"])
            historical = await self.call("handoff", task_id=key, revision=3)
            self.assertEqual(historical["claims"][0]["state"], "supported")
            detail = await self.call("handoff", task_id=key, revision=3, metadata_field="objective",
                                     watch_digest=preview["digest"])
            self.assertEqual(detail["value"], "QA")
            self.assertEqual(detail["watch_digest"], preview["digest"])
            await self.call("handoff", task_id=key, revision=3, metadata_field="objective",
                            watch_digest="1" * 64, error=True)
            for name, fields in [("select", dict(claim_ids=["invoice"])),
                                 ("recommend", dict(version="v1", conditions="test",
                                                    objective="one_probe", compare_history=True))]:
                result = await self.call(name, task_id=key, revision=3, watch_digest=preview["digest"], **fields)
                self.assertEqual(result["watch"], first["watch"])
                if name == "recommend":
                    self.assertFalse(result["history_effect"]["choice_changed"])
                    self.assertEqual(result["objective"], "one_probe")
                if name == "select":
                    self.assertFalse(result["included"])
                    self.assertTrue((await self.call(name, task_id=key, revision=3, **fields))["included"])
                await self.call(name, task_id=key, revision=3, watch_digest="1" * 64, error=True, **fields)
                await self.call(name, task_id=key, watch_digest=preview["digest"], error=True, **fields)
            await self.call("finish_task", task_id=key, expected_revision=3, conclusions=["invoice"],
                            result="Не принимать", error=True)
            verified = await self.call("verify_source", task_id=key, expected_revision=3, target="sample",
                                       conditions="test", sha256=entries[1]["sha256"], reason="Старая копия")
            self.assertEqual((verified["applicability"], verified["recorded_applicability"]), ("stale", "matched"))
            self.assertTrue(verified["watch"]["pending"])
            await self.call("confirm_scan", digest=preview["digest"], error=True)
            preview = await self.call("scan")
            await self.call("confirm_scan", digest=preview["digest"])
            await self.call("handoff", task_id=key, offset=1, revision=4, watch_digest=preview["digest"], error=True)
            self.assertEqual(self.store.get_task(key, "demo")["revision"], 5)
            self.assertEqual((await self.call("confirm_scan", digest=preview["digest"]))["status"], "repeated")
            rule = dict(key="orders.export", text="Формат CSV", kind="business", scope="orders",
                        reason="Контрагент", source="ADR-7", version="v1", conditions="prod")
            created = await self.call("publish_rule", **rule, expected_revision=0)
            self.assertTrue(created["rule"]["current"])
            await self.call("publish_rule", **rule, expected_revision=0, error=True)
            await self.call("retire_rule", key=rule["key"], expected_revision=1, reason="Закрыто")
            self.assertEqual((await self.call("rules", key=rule["key"]))["rules"], [])
            history = await self.call("rules", key=rule["key"], history=True)
            self.assertEqual(len(history["events"]), 2)

    async def test_byte_pagination_includes_metadata_and_does_not_skip_entries(self):
        long_text = "法" * 1500
        for i in range(10):
            self.store.publish_rule(f"long.{i}", long_text, "demo", expected_revision=0, kind="architecture",
                                    scope="項" * 500, reason=long_text, source="例" * 500, conditions="件" * 500,
                                    version="1")
        key = self.store.create_task("Длинные записи", "Я" * 2000, "Я" * 2000, "demo")["id"]
        self.store.claim_task(key, "demo", expected_revision=1)
        entries = [dict(kind="claim", id=f"c{i}", text="Ж" * 1000) for i in range(7)]
        self.store.checkpoint_task(key, "Я" * 2000, "И" * 4000, "demo", expected_revision=2, entries=entries)
        async with self.connect() as self.client:
            for method, group, extras, n in (("bootstrap", "tasks", {"include_done": True}, 11),
                                              ("rules", "rules", {}, 10)):
                seen = []
                before = None
                while True:
                    result = await self.call(method, limit=10, before_seq=before, **extras)
                    seen.extend(item["id"] for item in result[group])
                    before = result["before_seq"]
                    if not before:
                        break
                    self.assertLess(len(seen), n)
                self.assertEqual(len(seen), n)
                self.assertEqual(len(set(seen)), n)
            page = await self.call("handoff", task_id=key)
            self.assertTrue(page["metadata_omitted"])
            ids = [row["id"] for row in page["claims"]]
            while page["next_offset"]:
                page = await self.call("handoff", task_id=key, revision=3, offset=page["next_offset"])
                ids.extend(row["id"] for row in page["claims"])
            self.assertEqual(ids, [e["id"] for e in entries])
            self.assertEqual(len(page["task"]["result_preview"]), 180)
            self.store.claim_task(key, "demo", expected_revision=3)
            self.store.finish_task(key, "Закрыта", "demo", expected_revision=4)
            expected = {"objective": "Я" * 2000, "next_step": "Я" * 2000, "result": "И" * 4000}
            self.assertEqual(set(page["task"]["metadata_fields"]), set(expected))
            for name, value in expected.items():
                detail = await self.call("handoff", task_id=key, revision=3, metadata_field=name)
                self.assertEqual(detail["head"], page["task"]["head"])
                self.assertEqual(detail["value"], value)
            await self.call("handoff", task_id=key, metadata_field="result", error=True)
            await self.call("handoff", task_id=key, revision=3, metadata_field="result", offset=1, error=True)
            await self.call("handoff", task_id=key, revision=3, metadata_field="rule", error=True)

    async def test_one_review_of_many_observations_fits_in_a_single_event(self):
        key = self.store.create_task("Тест", "Сверка", "Сохранить", "demo")["id"]
        self.store.claim_task(key, "demo", expected_revision=1)
        entries = [dict(kind="claim", id="c", text="Контракт")]
        entries.extend(dict(kind="evidence", id=f"e{i}", text="Проверено", source="api", version="a",
                            conditions="test", claim="c", stance="supports") for i in range(50))
        self.store.checkpoint_task(key, "Далее", "Готово", "demo", expected_revision=2, entries=entries)
        change = dict(source="api", version="b", conditions="test", reason="Я" * 500)
        async with self.connect() as self.client:
            preview = await self.call("impact", change=change)
            await self.call("confirm_impact", change=change, digest=preview["digest"])
            history = await self.call("changes", after_seq=3, limit=1)
            self.assertEqual((history["cursor"], history["latest_seq"]), (4, 4))
            body = history["events"][0]["payload"]
            self.assertEqual(len(body["checks"]), 50)
            self.assertEqual(body["changes"], [change])
            first = await self.call("handoff", task_id=key)
            self.assertIsNotNone(first["next_offset"])

    async def test_one_large_event_never_bypasses_change_page_limit(self):
        source = self.root / "current"
        source.write_bytes(b"new")
        manifest = self.root / "many.json"
        sources = [dict(kind="file", path=source.name, source=f"job.{i}", conditions="Я" * 410) for i in range(60)]
        manifest.write_text(json.dumps({"workspace": "demo", "sources": sources}, ensure_ascii=False), encoding="utf-8")
        client = Store(self.db, actor="admin", watch=manifest)
        self.store.publish_rule("guard", "Сверить", "demo", kind="business", expected_revision=0, scope="app",
                            reason="Измерено", source="job.0", conditions=sources[0]["conditions"], sha256="0" * 64)
        client.scan("demo", confirm=client.scan("demo")["digest"])
        self.assertGreater(len(canonical(client.changes(1, "demo", 1)).encode()), 49152)
        async with self.connect() as self.client:
            await self.call("changes", after_seq=1, limit=1, error=True)
