"""Подтверждение переименований отдельно от отчёта, включая реальные CLI и MCP."""
import asyncio
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from continuum_next import ConflictError, Store
from continuum_next.ledger import canonical
from continuum_next.suggestions import save_suggestions, suggest

ROOT = Path(__file__).resolve().parents[1]


class OwnerBindings(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.store = Store(self.root / "example.db", actor="author")
        self.task = self.store.create_task("Экспорт", "Проверка", "Сверить", version="v1")["id"]
        self.store.claim_task(self.task, expected_revision=1)
        self.store.checkpoint_task(self.task, "Проверить", "Описание", expected_revision=2, release=False, entries=[
            dict(kind="claim", id="rows", text="Счётчик строк верен", test="test_rows"),
            dict(kind="claim", id="format", text="Формат", test="test_format"),
            dict(kind="claim", id="stage", text="Счётчик на стенде", scope="stage", test="test_rows"),
            dict(kind="claim", id="latency", text="delay <= 20", test="delay"),
            dict(kind="claim", id="old", text="Прежний вывод"),
            dict(kind="withdraw", target="old", reason="Снято с поддержки")])
        self.identity = dict(source="ci:count-v2", conditions="local", check="export_row_count")
        self.binding = dict(self.identity, project_version="v1", claim="rows")
        self.signals = [dict(self.identity, output="3 passed"),
                        dict(source="analysis:6", conditions="local", hypothesis="Счётчик", inputs=["ci:count-v2"])]
        self.args = ["-B", "-X", "utf8", "-m", "continuum_next", "--db", str(self.store.path), "--actor", "author"]
        self.save_args = dict(expected_revision=3, result="OK", next_step="Сверить")

    def cli(self, *args, code=0):
        reply = subprocess.run([sys.executable, *self.args, "--json", *map(str, args)], cwd=ROOT, timeout=30,
                               encoding="utf-8", capture_output=True)
        self.assertEqual(reply.returncode, code, reply.stderr)
        self.assertNotIn("Traceback", reply.stderr)
        if not code:
            return json.loads(reply.stdout)

    def assert_published(self, response):
        self.assertTrue(response["recorded"])
        self.assertEqual(len(response["published"]), 2)
        self.assertEqual(response["selected_groups"], [0])
        self.assertEqual(self.store.audit()["events"], 4)
        packet = self.store.handoff(self.task)
        evidence, = packet["evidence"]
        claim, = [c for c in packet["claims"] if c["revision"] == 4]
        self.assertEqual((evidence["revision"], evidence["claim"], claim["requires"]), (4, "rows", ["rows"]))
        self.assertEqual(set(response["published"]), {evidence["id"], claim["id"]})

    def test_owner_agreement_is_per_report_and_explicitly_manual(self):
        before = canonical([self.signals, self.binding])
        free = suggest(self.store, self.task, self.signals)
        self.assertEqual(free["candidates"][0]["auto_blocked"], "new_check")
        waiting = suggest(self.store, self.task, self.signals, bindings=[])
        self.assertFalse(waiting["candidates"])
        self.assertEqual([s["reason"] for s in waiting["skipped"]], ["unresolved_binding", "unknown_input"])
        preview = suggest(self.store, self.task, self.signals, bindings=[self.binding])
        self.assertEqual(preview["report_sha256"], free["report_sha256"])
        self.assertEqual(preview["groups"], [{"id": 0, "signals": [0, 1]}])
        self.assertTrue(all(not c["auto_eligible"] and c["auto_blocked"] == "manual_binding"
                            for c in preview["candidates"]))
        self.assertEqual(canonical([self.signals, self.binding]), before)
        self.assertEqual(suggest(self.store, self.task, self.signals), free)
        args = dict(self.save_args, groups=[0], accept=preview["digest"])
        for changed in (None, [], [dict(self.binding, claim="format")], [dict(self.binding, source="other")]):
            with self.subTest(changed=changed), self.assertRaises(ConflictError):
                save_suggestions(self.store, self.task, self.signals, bindings=changed, **args)
        with self.assertRaises(ConflictError):
            save_suggestions(self.store, self.task, self.signals[::-1], bindings=[self.binding], **args)
        with self.assertRaisesRegex(ConflictError, "source_identity_unknown"):
            save_suggestions(self.store, self.task, self.signals, bindings=[self.binding], strict=True, **args)
        self.assertEqual(self.store.audit()["events"], 3)
        self.assert_published(save_suggestions(self.store, self.task, self.signals, bindings=[self.binding], **args))
        with self.assertRaises(ConflictError):
            save_suggestions(self.store, self.task, self.signals, bindings=[self.binding], **args)
        self.assertEqual(self.store.audit()["events"], 4)

    def test_strict_accepts_identity_after_reordering_but_not_an_obsolete_revision(self):
        signals = [self.signals[1], dict(self.signals[0], version="build-32")]
        plan = suggest(self.store, self.task, signals, bindings=[self.binding])
        self.store.checkpoint_task(self.task, "Сверить", "Изменение", expected_revision=3, release=False)
        args = dict(self.save_args, bindings=[self.binding], expected_revision=4, strict=True, groups=[0])
        with self.assertRaises(ConflictError):
            save_suggestions(self.store, self.task, signals, accept=plan["digest"], **args)
        self.assertEqual(self.store.audit()["events"], 4)
        current = suggest(self.store, self.task, signals, bindings=[self.binding])
        self.assertEqual([c["signal"] for c in current["candidates"]], [1, 0])
        saved = save_suggestions(self.store, self.task, signals, accept=current["digest"], **args)
        self.assertEqual(len(saved["published"]), 2)
        self.assertEqual(self.store.handoff(self.task)["evidence"][0]["version"], "build-32")

    def test_only_exact_live_targets_and_valid_maps_are_accepted(self):
        bad = [False, {}, "map.json", [0], [self.binding] * 65, b"[]" + b" " * 65535,
               [self.binding, dict(self.binding, claim="format")], [dict(self.binding, extra="no")]]
        for field, value in [("source", "elsewhere"), ("source", "a" * 501), ("check", "other"),
                             ("conditions", "test"), ("claim", "old"), ("claim", "missing"), ("claim", "stage"),
                             ("project_version", "v2"), ("claim", True), ("check", None)]:
            bad.append([dict(self.binding, **{field: value})])
        for bindings in bad:
            with self.subTest(value=str(bindings)[:140]), self.assertRaises(ValueError):
                suggest(self.store, self.task, self.signals, bindings=bindings)
        for change in (dict(claim="format"), dict(project_version="v0")):
            with self.assertRaises(ValueError):
                suggest(self.store, self.task, [dict(self.signals[0], **change)], bindings=[self.binding])
        self.assertEqual(self.store.audit()["events"], 3)

    def test_matching_is_per_environment_and_binding_order_is_immaterial(self):
        signals = [self.signals[0], dict(self.signals[0], conditions="stage", output="1 failed")]
        bindings = [self.binding, dict(self.binding, conditions="stage", claim="stage")]
        for rows in (signals, signals[::-1]):
            result = suggest(self.store, self.task, rows, bindings=bindings)
            self.assertEqual(result, suggest(self.store, self.task, rows, bindings=bindings[::-1]))
            self.assertEqual({c["conditions"]: (c["type"], c["claims"]) for c in result["candidates"]},
                             {"local": ("test", ["rows"]), "stage": ("counterexample", ["stage"])})
        explicit = [dict(self.signals[0], claim="rows")]
        previews = [suggest(self.store, self.task, explicit, bindings=b) for b in (None, [], [self.binding])]
        self.assertEqual(len({p["digest"] for p in previews}), 3)
        self.assertEqual(len({canonical(p["candidates"]) for p in previews}), 1)

    def test_binding_does_not_replace_a_machine_criterion(self):
        binding = dict(self.binding, check="latency_v2", claim="latency")
        signal = dict(self.identity, check="latency_v2", actual=23, expected=20, op="<=")
        signals = [dict(signal, expected=24), dict(self.signals[0], check="latency_v2"), signal]
        preview = suggest(self.store, self.task, signals, bindings=[binding])
        self.assertEqual([s["reason"] for s in preview["skipped"]], ["changed_criterion"] * 2)
        item, = preview["candidates"]
        self.assertEqual((item["type"], item["entries"][0]["stance"]), ("counterexample", "contradicts"))

    def test_owner_can_rename_a_generated_check_but_cannot_change_its_threshold(self):
        first = dict(self.identity, check="old_count", source="meter", actual=2, expected=2)
        plan = suggest(self.store, self.task, [first])
        target, = plan["candidates"][0]["claims"]
        save_suggestions(self.store, self.task, [first], accept=plan["digest"], **self.save_args)
        binding = dict(self.binding, claim=target)
        renamed = dict(self.identity, actual=2, expected=2)
        result = suggest(self.store, self.task, [renamed, dict(renamed, expected=3)], bindings=[binding])
        self.assertEqual(result["skipped"][0]["reason"], "changed_criterion")
        item, = result["candidates"]
        self.assertEqual((item["signal"], item["claims"], item["type"]), (0, [target], "observation"))

    def test_unresolved_input_cannot_fall_back_to_old_support_for_same_source(self):
        self.store.checkpoint_task(self.task, "Сверить", "Прежний отчёт", expected_revision=3, entries=[
            dict(kind="evidence", id="old-report", source="ci:count-v2", conditions="local", claim="format",
                 text="Отчёт другой проверки", stance="supports")])
        plan = suggest(self.store, self.task, self.signals[::-1], bindings=[])
        self.assertFalse(plan["candidates"])
        self.assertEqual([s["reason"] for s in plan["skipped"]], ["unresolved_binding"] * 2)

    def test_verified_receipt_cannot_auto_accept_a_related_check(self):
        signals = [dict(self.signals[0], project_version="v1"),
                   dict(self.signals[0], project_version="v1", check="test_client")]
        digest = sha256(canonical(signals).encode()).hexdigest()
        self.store.checkpoint_task(self.task, "Сверить", "Отчёт", expected_revision=3, entries=[
            dict(kind="claim", id="report", text="Отчёт собран"),
            dict(kind="claim", id="client", text="Клиент", test="test_client", requires=["rows"]),
            dict(kind="evidence", id="run", source="ci:count-v2", claim="report", stance="supports",
                 text="Отчёт", sha256=digest, conditions="local")])
        reviewer = Store(self.store.path, actor="reviewer")
        reviewer.claim_task(self.task, expected_revision=4)
        reviewer.verify_source(self.task, "run", expected_revision=5, sha256=digest, conditions="local", reason="OK")
        self.assertTrue(suggest(reviewer, self.task, signals)["candidates"][1]["auto_eligible"])
        answer = save_suggestions(reviewer, self.task, signals, bindings=[self.binding], auto_types=["test"],
                                  result="OK", next_step="Сверить", expected_revision=6)
        self.assertFalse(answer["recorded"])
        self.assertFalse(any(c["auto_eligible"] for c in answer["candidates"]))
        self.assertEqual(reviewer.audit()["events"], 6)

    def test_cli_preserves_raw_bytes_and_rejects_lost_or_changed_map(self):
        raw = (json.dumps(self.signals, indent=3) + "\n").replace("\n", "\r\n").encode()
        report, mapping = self.root / "report.json", self.root / "owner.json"
        report.write_bytes(raw)
        args = ["--signals", report, "--bindings", mapping]
        save = ["save", self.task, "--rev", "3", "--result", "Checked", "--next", "Next"]
        mapping.write_bytes(b'[{"check":"first","check":"last"}]')
        self.cli("suggest", self.task, *args, code=2)
        mapping.write_text(canonical([self.binding]), encoding="utf-8")
        self.cli(*save, "--bindings", mapping, code=2)
        plan = self.cli("suggest", self.task, *args)
        self.assertEqual(plan["report_sha256"], sha256(raw).hexdigest())
        save += ["--group", "0", "--accept", plan["digest"]]
        self.cli(*save, "--signals", report, code=3)
        mapping.write_text(canonical([dict(self.binding, claim="format")]), encoding="utf-8")
        self.cli(*save, *args, code=3)
        mapping.write_text(json.dumps([self.binding], indent=2), encoding="utf-8")
        self.assertEqual(self.store.audit()["events"], 3)
        self.assert_published(self.cli(*save, *args))
        self.cli(*save, *args, code=3)
        self.assertEqual(self.store.audit()["events"], 4)
        self.assertEqual(report.read_bytes(), raw)

    def test_cli_watch_rechecks_identity_without_reading_a_signal_file(self):
        commit = "b" * 40
        job = dict(kind="test", job=self.identity["check"], commit=commit)
        spec = dict(job, source=self.identity["source"], conditions="local", path="result.json")
        watch, mapping, result = self.root / "watch.json", self.root / "owner.json", self.root / spec["path"]
        watch.write_text(canonical(dict(workspace="lab", sources=[spec])), encoding="utf-8")
        mapping.write_text(canonical([self.binding]), encoding="utf-8")
        result.write_text(canonical(dict(job, status="passed", environment="local")), encoding="utf-8")
        args = ["--from-watch", "--bindings", mapping]
        self.cli("suggest", self.task, *args, code=2)
        plan = self.cli("--watch", watch, "suggest", self.task, *args)
        item, = plan["candidates"]
        self.assertEqual((item["claims"], item["auto_eligible"]), (["rows"], False))
        save = ["--watch", watch, "save", self.task, "--rev", "3", "--result", "CI", "--next", "Next", *args]
        self.cli(*save, "--auto-type", "test", code=2)
        result.write_text(canonical(dict(job, status="failed", environment="local")), encoding="utf-8")
        self.cli(*save, "--accept", plan["digest"], code=3)
        self.assertEqual(self.store.audit()["events"], 3)
        updated = self.cli("--watch", watch, "suggest", self.task, *args)
        saved = self.cli(*save, "--accept", updated["digest"])
        self.assertTrue(saved["recorded"])
        self.assertEqual(self.store.handoff(self.task)["evidence"][0]["stance"], "contradicts")

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    def test_mcp_stdio_and_cli_cannot_accept_each_others_digest(self):
        from mcp import Client, StdioServerParameters

        report, mapping = self.root / "report.json", self.root / "owner.json"
        report.write_bytes(canonical(self.signals).encode())
        mapping.write_bytes(canonical([self.binding]).encode())
        args = ["--signals", report, "--bindings", mapping]
        cli = self.cli("suggest", self.task, *args)
        params = StdioServerParameters(command=sys.executable, args=[*self.args, "serve"], cwd=ROOT)

        async def run():
            async with Client(params, mode="legacy", read_timeout_seconds=30) as client:
                async def call(name, kwargs, *, error=False):
                    reply = await client.call_tool("continuum_" + name, kwargs)
                    self.assertEqual(bool(reply.is_error), error, str(reply.content)[:350])
                    return reply.structured_content

                query = dict(task_id=self.task, signals=self.signals, bindings=[self.binding])
                for bad in (str(mapping), [dict(self.binding, extra="no")]):
                    await call("suggest", dict(query, bindings=bad), error=True)
                pending = await call("suggest", dict(query, bindings=[]))
                self.assertFalse(pending["candidates"])
                plan = await call("suggest", query)
                self.assertEqual(plan["report_sha256"], cli["report_sha256"])
                self.assertNotEqual(plan["digest"], cli["digest"])
                request = dict(query, **self.save_args, groups=[0], digest=plan["digest"])
                await call("accept_suggestions", dict(request, digest=cli["digest"]), error=True)
                await call("accept_suggestions", dict(request, bindings=None), error=True)
                self.cli("save", self.task, "--rev", "3", "--result", "OK", "--next", "Review", *args,
                         "--accept", plan["digest"], "--group", "0", code=3)
                self.assertEqual(self.store.audit()["events"], 3)
                self.assert_published(await call("accept_suggestions", request))
                await call("accept_suggestions", request, error=True)
                self.assertEqual(self.store.audit()["events"], 4)

        asyncio.run(run())
