import asyncio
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


SOURCE = "src/bids/prod.ts"
OLD = "src/bids/obsolete.ts"
NAME = "ArchiveIndex.loadRecords"
TARGET = dict(version="v2", conditions="prod")


def claim(key="result", **attrs):
    return dict(kind="claim", id=key, text="hidden conclusion", **attrs)


def obs(key="active1", source=SOURCE, **attrs):
    return dict(kind="evidence", id=key, claim="result", stance="supports", text="hidden observation",
                source=source, conditions="prod", sha256=sha256(b"initial").hexdigest()) | attrs


def withdraw(key):
    return dict(kind="withdraw", target=key, reason="hidden withdrawal")


def invalidate(key):
    return dict(kind="verification", target=key, verdict="invalidated", conditions="prod", reason="rejected")


class WarningBasis(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        self.file = root / "input.ts"
        self.file.write_bytes(b"initial")
        self.manifest = root / "watch.json"
        spec = dict(kind="file", path=self.file.name, source=SOURCE, conditions="prod")
        self.manifest.write_text(json.dumps(dict(workspace="lab", sources=[spec])), encoding="utf-8")
        self.db = Store(root / "ledger.sqlite", actor="writer", watch=self.manifest)

    def record(self, *batches):
        key = self.db.create_task(NAME, "Review", "Inspect", version="v2")["id"]
        self.db.claim_task(key, expected_revision=1)
        for revision, batch in enumerate(batches, 2):
            self.db.checkpoint_task(key, "Review", "Saved", expected_revision=revision, entries=batch,
                                    release=revision == len(batches) + 1)

    def both(self, query=SOURCE, **options):
        opts = dict(TARGET, query=query) | options
        reply = self.db.next_step(**opts)
        self.assertEqual(self.db.next_step(full_scan=True, **opts), reply)
        self.assertLessEqual(len(canonical(reply).encode()), opts.get("max_bytes", 4096))
        return reply

    def test_withdrawn_path_alone_cannot_authorize_another_source(self):
        self.record([claim(), obs(), obs("old2", OLD), withdraw("old2")])
        self.assertEqual(self.both()["decisions"][0]["basis"][0]["id"], "active1")
        self.assertEqual(self.both(OLD)["decisions"], [])

    def test_watch_change_after_withdrawal_survives_reindex_and_delta_without_writes(self):
        self.record([claim(), obs(), obs("old2", OLD), withdraw("old2")])
        cursor = self.both()["cursor"]
        self.file.write_bytes(b"changed")
        audit = self.db.audit()
        reply = self.both(cursor=cursor)
        self.assertEqual(self.db.audit(), audit)
        self.assertEqual(reply["delta"]["mode"], "replace")
        self.assertEqual(reply["decisions"], [])
        self.assertNotIn("hidden", canonical(reply))
        self.assertEqual(reply["warnings"], [
            dict(claim="result", path=["result"], reasons=["stale"], action="recheck",
                 basis=dict(id="active1", source=SOURCE, revision=3))])
        self.db.rebuild_index()
        self.assertEqual(self.both(cursor=cursor), reply)

    def test_three_levels_use_the_terminal_revision_not_a_later_unrelated_source(self):
        self.record([claim(), obs("old2", OLD), withdraw("old2")],
                    [obs("snapshot")],
                    [obs("other", "src/archive.ts"), invalidate("other"),
                     claim("middle", requires=["result"]), obs("middle1", "model", claim="middle"),
                     claim("final", requires=["middle"]), obs("final1", "view", claim="final")])
        self.file.write_bytes(b"changed")
        narrow = self.both(max_bytes=1024)
        self.assertFalse(narrow["warnings"])
        reply = self.both(cursor=narrow["resume"])
        self.assertEqual(reply["decisions"], [])
        self.assertEqual([w["path"] for w in reply["warnings"]],
                         [["result"], ["middle", "result"], ["final", "middle", "result"]])
        for warning in reply["warnings"]:
            self.assertEqual(warning["basis"], dict(id="snapshot", source=SOURCE, revision=4))

    def test_stale_counterexample_not_current_support(self):
        self.record([claim(), obs("counter", stance="contradicts"), obs("current", "src/other.ts")])
        self.file.write_bytes(b"changed")
        warning, = self.both()["warnings"]
        self.assertEqual(warning["reasons"], ["stale"])
        self.assertEqual(warning["basis"]["id"], "counter")

    def test_ambiguous_stale_evidence_omits_basis(self):
        self.record([claim(), obs()], [obs("second")])
        self.file.write_bytes(b"changed")
        warning, = self.both()["warnings"]
        self.assertEqual(warning["reasons"], ["stale"])
        self.assertNotIn("basis", warning)

    def test_watch_unavailable_skips_withdrawn_source(self):
        self.record([claim(), obs()], [obs("old2", OLD)], [withdraw("old2")])
        self.file.unlink()
        warning, = self.both()["warnings"]
        self.assertIn("watch_unconfirmed", warning["reasons"])
        self.assertEqual(warning["basis"], dict(id="active1", source=SOURCE, revision=3))

    def test_exclusion_by_invalidation_references_the_invalidated_observation(self):
        self.record([claim(), obs(), obs("old2", OLD)], [withdraw("old2"), invalidate("active1")])
        warning, = self.both()["warnings"]
        self.assertEqual((warning["action"], warning["reasons"]), ("exclude", ["invalidated"]))
        self.assertEqual(warning["basis"]["id"], "active1")

    def test_withdrawals_are_not_linked_to_unrelated_evidence_or_disclosed(self):
        self.record([claim(), obs(), claim("another"), obs("another1", OLD, claim="another")],
                    [withdraw("result"), withdraw("another1")])
        reply = self.both(NAME)
        self.assertNotIn("hidden", canonical(reply))
        self.assertEqual([(w["action"], w["reasons"]) for w in reply["warnings"]],
                         [("exclude", ["withdrawn"]), ("recheck", ["proposed"])])
        for warning in reply["warnings"]:
            self.assertNotIn("basis", warning)

    def test_counterexample_is_the_cause_of_a_direct_conflict(self):
        self.record([claim(), obs("counter", "src/other.ts", stance="contradicts"), obs()],
                    [obs("retired", OLD, stance="contradicts"), withdraw("retired")])
        warning, = self.both()["warnings"]
        self.assertEqual(warning["reasons"], ["contested"])
        self.assertEqual(warning["basis"], dict(id="counter", source="src/other.ts", revision=3))

    def test_disagreeing_alternatives_have_no_single_responsible_observation(self):
        self.record([claim(), obs(), claim("alternate", alternatives=["result"]),
                     obs("other", OLD, claim="alternate")])
        first, second = self.both()["warnings"]
        for warning in (first, second):
            self.assertEqual(warning["reasons"], ["contested"])
            self.assertNotIn("basis", warning)

    def test_unique_version_mismatch_before_a_different_issue(self):
        self.record([claim(), obs(project_version="v1"), obs("test", OLD, conditions="test")])
        warning, = self.both()["warnings"]
        self.assertEqual(warning["reasons"][0], "version_different")
        self.assertEqual(warning["basis"]["id"], "active1")

    def test_ambiguous_version_mismatch_has_no_arbitrary_reference(self):
        self.record([claim(), obs(project_version="v1"), obs("other", OLD, project_version="v0")])
        warning, = self.both()["warnings"]
        self.assertIn("version_different", warning["reasons"])
        self.assertNotIn("basis", warning)

    def test_origin_issue_precedes_local_basis(self):
        options = dict(kind="constraint", scope="client", source=OLD, conditions="prod", version="flag",
                       project_version="v2", expected_revision=0, reason="hidden reason")
        original = self.db.publish_rule("original", "hidden original", **options)
        self.db.publish_rule("copy", "hidden copy", origin_task=original["id"], origin_evidence="primary",
                             **options)
        self.db.retire_rule("original", "hidden correction", expected_revision=1)
        reply = self.both(OLD)
        warning, = reply["warnings"]
        self.assertEqual(warning["origin_issue"]["reason"], "retired")
        self.assertNotIn("basis", warning)
        self.assertNotIn("hidden", canonical(reply))

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    def test_cli_and_mcp_share_the_same_stale_warning(self):
        from mcp import Client, StdioServerParameters

        self.record([claim(), obs(), obs("old2", OLD), withdraw("old2")])
        self.file.write_bytes(b"changed")
        reply = self.both()
        args = ["-B", "-X", "utf8", "-m", "continuum_next", "--db", str(self.db.path),
                "--watch", str(self.manifest)]
        cli = [sys.executable, *args, "--json", "next-step", SOURCE, "--version", "v2", "--conditions", "prod"]
        self.assertEqual(json.loads(subprocess.check_output(cli, timeout=20)), reply)

        async def run():
            params = StdioServerParameters(command=sys.executable, args=[*args, "serve"])
            async with Client(params, mode="legacy", read_timeout_seconds=45) as client:
                result = await client.call_tool("continuum_next_step", dict(TARGET, query=SOURCE))
                self.assertEqual(result.structured_content, reply)

        asyncio.run(run())
        self.assertEqual(reply["warnings"][0]["basis"]["id"], "active1")
