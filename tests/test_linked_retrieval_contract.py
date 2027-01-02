"""Один журнал и одни права на чтение через Python, CLI и MCP stdio."""
import asyncio
import importlib.util
import json
import sys
import unittest

from continuum_next.ledger import canonical
import test_quote_hint
import test_select_refs
from test_select_refs import measured


TARGET = dict(version="v2", conditions="prod")
FLAGS = ["--version", "v2", "--conditions", "prod"]


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
class LinkedRetrievalContract(unittest.IsolatedAsyncioTestCase):
    record = test_select_refs.SelectRefs.record
    connect = test_select_refs.SelectRefs.connect
    call = test_select_refs.SelectRefs.call
    cli = test_quote_hint.QuoteHint.cli

    def setUp(self):
        test_select_refs.SelectRefs.setUp(self)
        self.client = [sys.executable, *self.args]

    async def compare(self, client, method, params, command):
        fields = params.copy()
        if method == "select":
            fields["ids"] = fields.pop("claim_ids")
        expected = getattr(self.store, method)(**fields)
        self.assertEqual(await self.call(client, method, **params), expected)
        output = await asyncio.to_thread(self.cli, ["--json", *command])
        self.assertEqual(json.loads(output), expected)
        return expected

    async def test_clarify_before_warning_about_the_disputed_method(self):
        method = "Manifest.listItems()"
        claim, support = measured("count", statement=method + " returns all items", quote=method + " produced 12")
        support.update(source="src/manifest.cjs", sha256="9" * 64)
        self.record([claim, support])
        counter = dict(support, id="dropped", stance="contradicts", text="assert.strictEqual(items.length, 11)")
        disputed = self.record([claim, support, counter])
        before = self.store.audit()
        async with self.connect() as client:
            async def ask(query):
                return await self.compare(client, "retrieve", dict(query=query, **TARGET), ["retrieve", query, *FLAGS])

            conflict = await ask(method + ", условия qa")
            aligned = await ask(method + ", условия prod")
            corrected = await ask(method)
        self.assertEqual(self.store.audit(), before)
        with self.subTest(stage="conflicting_fields"):
            self.assertEqual((conflict["route"], conflict["status"], conflict["reason"]),
                             ("clarify", "needs_input", "conflicting_fields"))
            self.assertIsNone(conflict["result"])
            self.assertIsNone(conflict["next_page"])
        with self.subTest(stage="aligned_question"):
            self.assertEqual(aligned["route"], "context")
            card = aligned["result"]["matches"][0]
            self.assertEqual(card["task_id"], disputed)
            self.assertEqual(card["claims"][0]["action"], "recheck")
            self.assertIn("contested", card["claims"][0]["reasons"])
        with self.subTest(stage="corrected_target"):
            self.assertEqual((corrected["route"], corrected["status"]), ("next_step", "blocked"))
            step = corrected["result"]
            self.assertEqual(step["task"]["task_id"], disputed)
            self.assertFalse(step["decisions"])
            self.assertIn("contested", step["warnings"][0]["reasons"])

    async def test_retrieve_hint_expires_when_only_the_origin_changes(self):
        source = self.record(measured("scale"))
        self.store.finish_task(source, "Checked", conclusions=["scale"], expected_revision=3, **TARGET)
        quote = "Измеренная масса 34 кг. " * 57 + "Весы поверены."
        rule = self.store.publish_rule("weight", "34 kg", kind="business", scope="client", reason=quote,
                                       conditions="prod", source="meter.scale", version="r1", origin_task=source,
                                       origin_evidence="obs.scale", expected_revision=0)["id"]
        params = dict(task_id=rule, claim_ids=["rule"], max_bytes=2048, **TARGET)
        args = ["retrieve", "--task", rule, "--claim", "rule", "--max-bytes", "2048", *FLAGS]

        async def replay(client):
            reply = await self.compare(client, "retrieve", params, args)
            self.assertEqual((reply["status"], reply["fallback"], reply["next_page"]),
                             ("partial", "evidence_refs", None))
            pin = reply["result"]
            report = await asyncio.to_thread(self.cli, args)
            self.assertNotIn("Измеренная масса", report + canonical(reply))
            with self.subTest(stage="snapshot"):
                self.assertTrue(pin.get("snapshot"))
            self.assertEqual(report.count("Цитаты: show "), 1, report)
            command = test_quote_hint.quote_command(report, rule, ["rule"], ["primary"])
            output = await asyncio.to_thread(self.cli, command)
            self.assertIn(quote, output)
            return pin, command

        async with self.connect() as client:
            with self.subTest(stage="printed_command"):
                before = self.store.audit()
                old, command = await replay(client)
                self.assertEqual(self.store.audit(), before)
                self.store.reopen_task(source, "Recalibrate", "Check", expected_revision=4)
                after = self.store.audit()
                message = await asyncio.to_thread(self.cli, command, status=3)
                self.assertNotIn("Измеренная масса", message)
                fresh, _ = await replay(client)
                self.assertEqual(self.store.audit(), after)
                self.assertEqual((fresh["revision"], fresh["head"]), (old["revision"], old["head"]))
                self.assertNotEqual(fresh["snapshot"], old["snapshot"])

    async def test_implicit_version_then_only_the_dependent_claims_quotes(self):
        base, prod = measured("base", quote="Production reading")
        qa = dict(prod, id="qa", conditions="qa", text="QA reading")
        prior = dict(prod, id="prior", project_version="v1", text="Obsolete reading")
        child, check = measured("child", "base")
        check["source"] = prod["source"]
        task = self.record([base, prod, qa, prior, child, check])
        refs = dict(strict=True, require_origin=True, evidence_mode="refs")
        flags = ["--require-origin", "--evidence-mode", "refs"]
        before = self.store.audit()
        async with self.connect() as client:
            found = await self.compare(client, "context", dict(query=prod["source"], for_use=True, **refs),
                                       ["--strict", "context", prod["source"], "--for-use", *flags])
            page = await self.compare(client, "select", dict(task_id=task, claim_ids=["child"], page="first", **refs),
                                      ["--strict", "select", task, "child", "--page", "first", *flags])
            pin = dict(task_id=task, revision=page["revision"], head=page["head"], snapshot=page["snapshot"],
                       live=True, strict=True, require_origin=True, claim_ids=["child"])
            show = ["--strict", "show", task, "--at", str(pin["revision"]), "--head", pin["head"], "--live",
                    "--require-origin", "--snapshot", pin["snapshot"], "--claim-ids", "child", "--evidence-ids"]
            ids = [obs["id"] for row in page["basis"] + page["included"] for obs in row["evidence"]
                   if obs.get("text_omitted")]
            self.assertCountEqual(ids, ["obs.base", "obs.child"])
            quotes = await self.compare(client, "handoff", dict(pin, evidence_ids=ids), [*show, *ids])
            self.assertEqual({e["id"]: e["text"] for e in quotes["evidence"]},
                             {prod["id"]: prod["text"], check["id"]: check["text"]})
            mixed = dict(pin, evidence_ids=[*ids, "qa"])
            with self.assertRaisesRegex(ValueError, "unavailable") as denied:
                self.store.handoff(**mixed)
            errors = await self.call(client, "handoff", error=True, **mixed)
            errors += await asyncio.to_thread(self.cli, [*show, *ids, "qa"], status=2)
            for obs in (qa, prior, prod, check):
                self.assertNotIn(obs["text"], errors + str(denied.exception))
        self.assertEqual(self.store.audit(), before)
        with self.subTest(stage="implicit_version"):
            claims = found["matches"][0]["claims"]
            available = {e["id"] for row in claims for e in row["evidence"] if e.get("text_omitted")}
            self.assertEqual(available, {"obs.base", "qa", "obs.child"})
        with self.subTest(stage="dependent_basis"):
            for obs in page["basis"][0].get("inapplicable", []):
                self.assertFalse({"text", "verification", "text_omitted"} & obs.keys(), obs["id"])
