"""Один журнал и одна текущая сверка для Python, CLI и настоящего MCP stdio."""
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
from test_cn_delivery import snapshot


class RetrievalInterfaces(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    async def test_source_environment_and_causal_basis_across_transports(self):
        from mcp import Client, StdioServerParameters

        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            path = root / "stock.py"
            path.write_bytes(b"one")
            watch = root / "profile.json"
            source = "store/stock.py"
            watch.write_text(json.dumps(dict(workspace="lab", sources=[
                dict(kind="file", path=path.name, source=source, conditions="west")
            ])), encoding="utf-8")
            db = Store(root / "test.db", watch=watch, actor="author")

            def add(name, env, src, *, retired=False):
                uid = db.create_task(name, "Check", "Inspect", version="r9")["id"]
                db.claim_task(uid, expected_revision=1)
                obs = dict(kind="evidence", id="current", claim="units", text="sample", stance="supports",
                           conditions=env, source=src, sha256=sha256(b"one").hexdigest())
                entries = [dict(kind="claim", id="units", text="private conclusion"), obs]
                if retired:
                    entries.extend([dict(obs, id="retired", source="store/retired.py"),
                                    dict(kind="withdraw", target="retired", reason="replaced")])
                db.checkpoint_task(uid, "saved", "verify", entries=entries, expected_revision=2)
                return uid

            wanted = add("StockLedger.read_count", "west", source, retired=True)
            add("StockLedger.read_count", "east", source)
            add("StockLedger.saveCount / BillingCache.readCount", "west", "store/other.py")
            path.write_bytes(b"two")
            before = snapshot(db.path)
            argv = ["-B", "-X", "utf8", "-m", "continuum_next", "--db", str(db.path),
                    "--watch", str(watch)]
            params = StdioServerParameters(command=sys.executable, args=[*argv, "serve"])
            async with Client(params, mode="legacy", read_timeout_seconds=45) as client:
                for query in ("BillingCache.saveCount", source, "StockLedger.readCount"):
                    with self.subTest(query=query):
                        args = dict(query=query, conditions="west", version="r9", max_bytes=2048)
                        answer = db.next_step(**args)
                        self.assertEqual(answer, db.next_step(**args, full_scan=True))
                        self.assertLessEqual(len(canonical(answer).encode()), args["max_bytes"])
                        cli = subprocess.check_output(
                            [sys.executable, *argv, "--json", "next-step", query, "--version", "r9",
                             "--conditions", "west", "--max-bytes", "2048"], timeout=30)
                        self.assertEqual(json.loads(cli), answer)
                        response = await client.call_tool("continuum_next_step", args)
                        self.assertFalse(response.is_error, str(response.content)[:500])
                        self.assertEqual(response.structured_content, answer)
                        self.assertFalse(answer["decisions"])
                        self.assertNotIn("private conclusion", canonical(answer))
                        if query == "BillingCache.saveCount":
                            self.assertIsNone(answer["task"])
                            self.assertEqual(answer["match_status"], "insufficient")
                        else:
                            self.assertEqual(answer["task"]["task_id"], wanted)
                            self.assertEqual(answer["other_matches"], 1)
                            warning, = answer["warnings"]
                            self.assertIn("stale", warning["reasons"])
                            self.assertEqual(warning["basis"], dict(id="current", revision=3, source=source))
            self.assertEqual(before, snapshot(db.path))
            self.assertTrue(db.audit(diagnostics=True)["index_ready"])
            db.rebuild_index(staged=True)
            self.assertEqual(answer, db.next_step(**args))
