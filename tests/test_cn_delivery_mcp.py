"""Проверенная сдача через настоящий stdio: политика сохраняется между писателями."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

from continuum_next import Store
from continuum_next.ledger import canonical
from test_cn_delivery import claim, proof, snapshot, TARGET


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
class DeliveryOverMCP(unittest.IsolatedAsyncioTestCase):
    async def test_scan_pages_include_the_entire_fragment_group(self):
        from test_cn_openapi import spec

        specs = [spec(f"part-{i}", leaf=f"quantity{i}") for i in range(96)]
        await self.check_scan_pages(specs, b'{"openapi":"3.1.0","paths":{}}')

    async def test_scan_pages_include_all_python_definitions(self):
        from test_python_definition import spec

        specs = [spec(f"order{i}") for i in range(64)]
        code = "".join(f"def {item['symbol']}(): return 1\n" for item in specs).encode()
        await self.check_scan_pages(specs, code)

    async def test_scan_pages_include_all_json_pointers(self):
        from test_json_pointer import spec

        specs = [spec(f"/{i}", source=f"field{i}") for i in range(96)]
        await self.check_scan_pages(specs, canonical(list(range(96))).encode())

    async def test_scan_pages_include_all_toml_keys(self):
        from test_toml_key import spec

        specs = [spec("tool", f"key{i}", source=f"field{i}") for i in range(96)]
        content = "".join(f"tool.key{i} = {i}\n" for i in range(96))
        await self.check_scan_pages(specs, content.encode())

    async def test_scan_pages_include_filesets_and_reject_a_changed_set(self):
        from test_watch_fileset import spec

        specs = [spec(source=f"part-{i}", pattern=f"part-{i}-*.sql") for i in range(32)]
        await self.check_scan_pages(specs, b"SELECT 1", member="part-3-query.sql")

    async def check_scan_pages(self, specs, content, *, member=None):
        from mcp import Client, StdioServerParameters

        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            db, source, profile = root / "trial.db", root / specs[0]["path"], root / "watch.json"
            if member:
                source.mkdir()
                source = source / member
            source.write_bytes(content)
            profile.write_text(canonical(dict(workspace="lab", sources=specs)), encoding="utf-8")
            expected = Store(db, watch=profile).scan()
            server = StdioServerParameters(command=sys.executable, args=[
                "-B", "-m", "continuum_next", "--db", str(db), "--watch", str(profile), "serve"])
            async with Client(server) as client:
                options = {}
                signals, changes = [], []
                for _ in range(20):
                    response = await client.call_tool("continuum_scan", options, read_timeout_seconds=30)
                    self.assertFalse(response.is_error, str(response.content)[:500])
                    page = response.structured_content
                    self.assertLessEqual(len(canonical(page).encode()), 24576)
                    signals.extend(page["signals"])
                    changes.extend(page["changes"])
                    if page["next_offset"] is None:
                        break
                    options = dict(offset=page["next_offset"], digest=page["digest"])
                self.assertEqual(signals, expected["signals"])
                self.assertEqual(changes, expected["changes"])
                self.assertIn("digest", options)
                source.write_bytes(b"{}")
                rejected = await client.call_tool("continuum_scan", options, read_timeout_seconds=30)
                self.assertTrue(rejected.is_error)
                self.assertIn("review changed", str(rejected.content))

    async def test_stale_delivery_rejected_and_fresh_one_persisted(self):
        from mcp import Client, StdioServerParameters

        def session(actor):
            return Client(StdioServerParameters(command=sys.executable, args=[
                "-B", "-m", "continuum_next", "--db", str(db), "--actor", actor,
                "--watch", str(profile), "--workspace", "lab", "serve"]))

        async def call(tool, *, refusal=None, **fields):
            response = await client.call_tool("continuum_" + tool, fields, read_timeout_seconds=30)
            self.assertEqual(bool(response.is_error), refusal is not None, str(response.content)[:500])
            if refusal:
                self.assertIn(refusal, str(response.content))
            else:
                return response.structured_content

        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            db, source, profile = root / "trial.db", root / "api.txt", root / "watch.json"
            source.write_bytes(b"A")
            profile.write_text(canonical(dict(workspace="lab", sources=[
                dict(kind="file", source="api", conditions="local", path="api.txt")
            ])), encoding="utf-8")
            async with session("author") as client:
                created = await call("create_task", title="OrdersTotal", objective="inspect", next_step="measure",
                                     version="v1", required_conclusions=["count"])
                key = created["task"]["id"]
                await call("claim_task", task_id=key, expected_revision=1)
                await call("checkpoint_task", task_id=key, expected_revision=2, result="old answer 2381",
                           next_step="check", entries=[claim("count") | {"text": "count is valid"}, proof("count")])
            source.write_bytes(b"B")
            async with session("reader") as client:
                packet = await call("next_step", query="OrdersTotal", **TARGET)
                self.assertEqual(packet["task"]["task_id"], key)
                self.assertEqual(packet["warnings"][0]["action"], "recheck")
                selected = await call("select", task_id=key, claim_ids=["count"], **TARGET)
                self.assertFalse(selected["included"])
                self.assertNotIn("old answer 2381", canonical([packet, selected]))
                await call("claim_task", task_id=key, expected_revision=3)
                args = dict(task_id=key, expected_revision=4, result="updated", **TARGET)
                before = snapshot(db)
                await call("finish_task", conclusions=[], refusal="missing required", **args)
                await call("finish_task", conclusions=["count"], refusal="source changed", **args)
                self.assertEqual(before, snapshot(db))
                evidence = proof("count", value=b"B", suffix=".new") | {"text": "fresh measurement"}
                completed = await call("finish_task", conclusions=["count"], entries=[evidence], **args)
                self.assertEqual(completed["task"]["completion"], "verified")
            instance = Store(db, watch=profile, create=False)
            self.assertEqual(instance.get_task(key)["completion"], "verified")
            self.assertEqual(instance.audit()["events"], 5)
            result = instance.select(key, ["count"], **TARGET)
            self.assertEqual([e["id"] for e in result["included"][0]["evidence"]], ["proof.count.new"])
            self.assertNotIn("old answer 2381", canonical(result))
