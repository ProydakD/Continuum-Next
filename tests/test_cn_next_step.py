import asyncio
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from continuum_next import Store
from continuum_next.ledger import canonical, require_complete_handoff
from continuum_next.next_step import next_step


SOURCE = "trading/lots/readReserve.ts"
TARGET = dict(version="v2", conditions="dev")


class NextStep(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.store = Store(self.root / "records.sqlite", actor="writer")

    def record(self, source, *, version="v2", workspace="lab", title="Review", extra=(),
               required=None, **attrs):
        store = self.store
        key = store.create_task(title, "Review", "untrusted", workspace, version=version,
                                required_conclusions=required)["id"]
        store.claim_task(key, workspace, expected_revision=1)
        entries = [dict(kind="claim", id="result", text="hidden answer", **attrs),
                   dict(kind="evidence", id="obs", claim="result", stance="supports", text="hidden answer",
                        source=source, conditions="dev", sha256=sha256(b"old").hexdigest()), *extra]
        store.checkpoint_task(key, "untrusted", "untrusted", workspace, expected_revision=2, entries=entries)
        return key

    def both(self, query=SOURCE, workspace="lab", **params):
        opts = dict(TARGET, query=query) | params
        result = next_step(self.store, workspace, **opts)
        self.assertEqual(next_step(self.store, workspace, full_scan=True, **opts), result)
        self.assertLessEqual(len(canonical(result).encode()), opts.get("max_bytes", 4096))
        return result

    def test_exact_source_not_permuted_dirs_attempt_or_same_basename(self):
        key = self.record(SOURCE, version="v1")
        for path in ("lots/trading/readReserve.ts", "trading/lots/read.ts", "storage/readReserve.ts",
                     "trading/lots.ts", "trading/lots/readReserve.tsx"):
            self.record(path)
        self.record(SOURCE, workspace="other")
        for path in (SOURCE, SOURCE.replace("/", "\\")):
            result = self.both(path)
            self.assertEqual((result["task"]["task_id"], result["other_matches"]), (key, 0))
            self.assertEqual(result["decisions"], [])
            self.assertIn("version_different", result["warnings"][0]["reasons"])
            self.assertEqual(result["warnings"][0]["basis"]["source"], SOURCE)
            self.assertNotIn("hidden answer", canonical(result))
        for q in ("anatomy/teeth/classifyMolar.ts", "trading/lots/readReseve.ts", SOURCE.upper(), "./" + SOURCE):
            self.assertEqual(self.both(q)["match_status"], "insufficient")
        self.assertEqual(self.both(SOURCE.upper(), case_sensitive=False)["task"]["task_id"], key)
        self.assertNotEqual(self.both(workspace="other")["task"]["task_id"], key)
        win = self.record(r"C:\My Work\readReserve.ts")
        self.assertIsNone(self.both("c:/my work/readreserve.ts")["task"])
        self.assertEqual(self.both("c:/my work/readreserve.ts", case_sensitive=False)["task"]["task_id"], win)

    def test_words_names_negatives_and_damaged_index(self):
        key = self.record(SOURCE, title="Сбой авторизации AuditEngine.readSummary")
        for query in ("login failure", "ошибка входа", "read_summary", "AuditEngine.readSummary"):
            self.assertEqual(self.both(query)["task"]["task_id"], key)
        for query in ("AuditEngine.writeSummary", ".ts", "ts", "to the", "ошибка сборки"):
            self.assertIsNone(self.both(query)["task"])
        with self.store._tx(write=True) as db:
            db.execute("DELETE FROM search_terms WHERE workspace='lab'")
        self.assertEqual(self.both()["task"]["task_id"], key)
        self.store.rebuild_index()
        self.assertEqual(self.both("read_summary")["task"]["task_id"], key)

    def test_explicit_code_does_not_fall_back_to_vector_similarity(self):
        key = self.record(SOURCE, title="AuditEngine.readSummary")
        # Несуществующий каталог: даже попытка загрузить encoder здесь была бы ошибкой.
        self.store = Store(self.store.path, encoder_dir=self.root / "missing", create=False)
        self.assertEqual(self.both("AuditEngine.readSummary")["task"]["task_id"], key)
        self.assertEqual(self.both("read_summary")["task"]["task_id"], key)
        for name in ("AuditEngine.writeSummary", "sendBroadcast", ".ts"):
            self.assertIsNone(self.both(name)["task"])

    def test_retired_origin_remains_a_warning_not_a_current_copy(self):
        opts = dict(kind="constraint", scope="client", source=SOURCE, conditions="dev", version="flag",
                    project_version="v2", expected_revision=0, reason="untrusted value")
        original = self.store.publish_rule("source", "obsolete value", **opts)
        published = self.store.publish_rule("copy", "obsolete copy", origin_task=original["id"],
                                            origin_evidence="primary", **opts)
        self.store.retire_rule("source", "untrusted correction", expected_revision=1)
        audit = self.store.audit()
        reply = self.both()
        self.assertEqual(reply["task"]["task_id"], published["id"])
        self.assertEqual(reply["decisions"], [])
        self.assertEqual(reply["warnings"][0]["origin_issue"]["reason"], "retired")
        self.assertEqual(reply["next_check"]["task_id"], original["id"])
        self.assertNotIn("obsolete", canonical(reply))
        self.assertEqual(audit, self.store.audit())

    def test_failed_attempt_only_points_to_history_never_to_a_decision(self):
        attempt = dict(kind="attempt", id="prior", hypotheses=["result"], status="failed", version="v2",
                       text="unsafe step", source="other/source.ts", conditions="dev", seconds=3, cost=0,
                       retry_when="unsafe trigger", result="unsafe answer")
        self.record(SOURCE, extra=[attempt])
        self.assertIsNone(self.both(attempt["source"])["task"])
        for conditions, guidance in (("dev", "avoid_repeat"), ("stage", "compare_conditions")):
            page = self.both(conditions=conditions)
            self.assertEqual(page["failures"][0]["guidance"], guidance)
            self.assertNotIn("unsafe", canonical(page))
            self.assertNotIn("untrusted", canonical(page).replace("untrusted_data", ""))

    @staticmethod
    def entries(count, *, linked=False):
        items = []
        for number in range(count):
            key = f"more{number}"
            parent = "result" if not number else f"more{number - 1}"
            items.extend([dict(kind="claim", id=key, text="много текста " * 14,
                               requires=[parent] if linked else []),
                          dict(kind="evidence", id="obs" + key, claim=key, stance="supports",
                               source="local", text="extra", version="schema", conditions="dev")])
        return items

    def test_no_partial_chain_even_at_1024_and_resume_at_larger_budget(self):
        self.record(SOURCE, extra=self.entries(5, linked=True))
        for cap in (1024, 2048):
            narrow = self.both(max_bytes=cap)
            self.assertTrue(narrow["truncated"])
            self.assertFalse(narrow["decisions"])
            self.assertIsNone(narrow["cursor"])
            with self.assertRaisesRegex(ValueError, "complete handoff"):
                require_complete_handoff(narrow, "select")
            required = narrow["minimum_bytes"]
            self.assertGreater(required, cap)
            with self.assertRaisesRegex(ValueError, str(required)):
                self.both(max_bytes=required - 1, cursor=narrow["resume"])
            full = self.both(max_bytes=required, cursor=narrow["resume"])
            self.assertEqual(len(canonical(full).encode()), required)
            self.assertEqual(len(full["decisions"]), 6)
            self.assertFalse(full["truncated"])
        for cap in (1, 1023, 24577, True):
            with self.assertRaisesRegex(ValueError, "max_bytes"):
                self.both(max_bytes=cap)
        for flag in ("case_sensitive", "full_scan"):
            with self.assertRaisesRegex(ValueError, flag):
                next_step(self.store, "lab", query=SOURCE, **TARGET, **{flag: 1})

    def test_policy_ships_together_and_reports_missing(self):
        required = ["result", "more0", "more1", "more2", "missing"]
        self.record(SOURCE, required=required, extra=self.entries(3))
        small = self.both(max_bytes=2048)
        self.assertFalse(small["decisions"])
        self.assertTrue(small["truncated"])
        full = self.both(max_bytes=8192)
        self.assertEqual(full["warnings"][0]["reasons"], ["missing_required"])
        self.assertEqual(full["next_check"]["claim"], "missing")

    def test_one_page_and_delta_skip_reading_all_task_heads(self):
        self.record(SOURCE, extra=[
            dict(kind="claim", id="second", text="another answer"),
            dict(kind="evidence", id="other", claim="second", stance="supports", text="another measurement",
                 source=SOURCE, conditions="dev", version="meter")])
        with patch("continuum_next.next_step._workspace_heads", side_effect=AssertionError):
            first = self.both()
            self.assertEqual(len(first["decisions"]), 2)
            self.assertIsNone(first["next_page"])
            self.assertEqual(self.both(cursor=first["cursor"])["delta"]["mode"], "unchanged")

    def test_pages_advance_and_changes_invalidate_page_but_not_delta(self):
        key = self.record(SOURCE, extra=self.entries(12))
        initial = self.both(max_bytes=2048)
        self.assertTrue(initial["next_page"])
        rows = list(initial["decisions"])
        page = initial
        for _ in range(12):
            if not page["next_page"]:
                break
            page = self.both(max_bytes=4096, cursor=page["next_page"])
            rows.extend(page["decisions"])
        self.assertIsNone(page["next_page"])
        self.assertEqual(rows, self.both(max_bytes=24576)["decisions"])
        delta = page["cursor"]
        same = self.both(cursor=delta)
        self.assertEqual(same["delta"]["mode"], "unchanged")
        self.assertFalse(same["decisions"])
        for other in (dict(query="missing"), dict(workspace="other"), dict(version="v3"),
                      dict(case_sensitive=False), dict(conditions="other")):
            with self.assertRaisesRegex(ValueError, "cursor"):
                self.both(cursor=delta, **other)
        for bad in (1, "", "p.not-a-page", "d" * 257, delta[:-2]):
            with self.assertRaisesRegex(ValueError, "cursor"):
                self.both(cursor=bad)
        self.store.claim_task(key, expected_revision=3)
        with self.assertRaisesRegex(ValueError, "restart"):
            self.both(cursor=initial["next_page"])
        changed = self.both(cursor=delta)
        self.assertEqual(changed["delta"]["mode"], "replace")
        self.assertEqual(changed["task"]["revision"], 4)

    def test_source_shift_without_an_event_cannot_splice_pages_or_preserve_use(self):
        self.record(SOURCE, extra=self.entries(5))
        watch = self.root / "watch.json"
        spec = dict(kind="file", path="fixture", source=SOURCE, conditions="dev")
        watch.write_text(json.dumps(dict(workspace="lab", sources=[spec])), encoding="utf-8")
        source = self.root / "fixture"
        source.write_bytes(b"old")
        self.store = Store(self.store.path, watch=watch, create=False)
        page = self.both(max_bytes=2048)
        self.assertTrue(page["next_page"])
        delta = self.both(max_bytes=8192)["cursor"]
        source.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "restart"):
            self.both(cursor=page["next_page"])
        changed = self.both(cursor=delta, max_bytes=8192)
        self.assertEqual(changed["delta"]["mode"], "replace")
        self.assertEqual(changed["warnings"][0]["claim"], "result")
        self.assertNotIn("hidden answer", canonical(changed))

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    def test_python_cli_and_mcp_share_pages_and_reject_stale_cursor(self):
        from mcp import Client, StdioServerParameters

        key = self.record(SOURCE, extra=self.entries(5))
        opts = dict(TARGET, query=SOURCE.upper(), case_sensitive=False, max_bytes=2048)
        first = self.store.next_step(**opts)
        self.assertTrue(first["next_page"])
        argv = ["-B", "-X", "utf8", "-m", "continuum_next", "--db", str(self.store.path)]
        cli = [sys.executable, *argv, "--json", "next-step", SOURCE.upper(), "--ignore-case",
               "--version", "v2", "--conditions", "dev", "--max-bytes", "2048"]
        second = json.loads(subprocess.check_output([*cli, "--cursor", first["next_page"]], timeout=20))
        self.assertEqual(second, self.store.next_step(**opts, cursor=first["next_page"]))

        async def run():
            params = StdioServerParameters(command=sys.executable, args=[*argv, "serve"])
            async with Client(params, mode="legacy", read_timeout_seconds=45) as client:
                reply = await client.call_tool("continuum_next_step", opts)
                self.assertEqual(reply.structured_content, first)
                request = dict(opts, cursor=first["next_page"])
                reply = await client.call_tool("continuum_next_step", request)
                self.assertEqual(reply.structured_content, second)
                self.store.claim_task(key, expected_revision=3)
                rejected = await client.call_tool("continuum_next_step", request)
                self.assertTrue(rejected.is_error)
                self.assertIn("restart", str(rejected.content))

        asyncio.run(run())
        rejected = subprocess.run([*cli, "--cursor", first["next_page"]], capture_output=True, timeout=20)
        self.assertEqual(rejected.returncode, 2)
        self.assertIn(b"restart", rejected.stderr)

    def test_new_reader_without_id_gets_current_then_changed_and_missing(self):
        watch = self.root / "watch.json"
        source = self.root / "reader.ts"
        source.write_bytes(b"old")
        spec = dict(kind="file", path=source.name, source=SOURCE, conditions="dev")
        watch.write_text(json.dumps(dict(workspace="lab", sources=[spec])), encoding="utf-8")
        key = self.record(SOURCE, complete_basis=True)
        code = """
import json, sys
from continuum_next import Store
from continuum_next.next_step import next_step
store = Store(sys.argv[1], watch=sys.argv[2], create=False)
print(json.dumps(next_step(store, 'lab', query=sys.argv[3], version='v2', conditions='dev')))
"""

        def read():
            return json.loads(subprocess.check_output(
                [sys.executable, "-B", "-X", "utf8", "-c", code, str(self.store.path), str(watch), SOURCE]))

        result = read()
        self.assertEqual(result["task"]["task_id"], key)
        self.assertEqual(result["decisions"][0]["action"], "use")
        self.assertFalse(result["next_check"]["verified"])
        for contents in (b"new", None):
            if contents:
                source.write_bytes(contents)
            else:
                source.unlink()
            result = read()
            self.assertEqual(result["task"]["task_id"], key)
            self.assertEqual(result["decisions"], [])
            self.assertEqual(result["warnings"][0]["action"], "recheck")
            self.assertEqual(result["next_check"], dict(operation="review", claim="result"))
            self.assertNotIn("hidden answer", json.dumps(result))
