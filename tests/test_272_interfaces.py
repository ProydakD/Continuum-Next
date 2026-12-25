"""Один совет на трёх интерфейсах; история не даёт разрешения на сдачу."""
import asyncio
import importlib.util
import json
import sys
import unittest
from unittest.mock import patch

from continuum_next import ConflictError
from continuum_next.ledger import canonical
from examples.planning_session import TARGET, experiments, measure, record
from test_270_interfaces import InterfaceFixture
from test_cn_delivery import snapshot


class HistoricalDelivery(InterfaceFixture, unittest.TestCase):
    def finish(self, revision):
        return self.db.finish_task(self.key, "Есть сигнал", expected_revision=revision, strict=True,
                                   conclusions=["west"], **TARGET)

    def reject(self, revision):
        before = snapshot(self.db.path)
        with self.assertRaises(ConflictError):
            self.finish(revision)
        self.assertEqual(snapshot(self.db.path), before)

    def test_only_a_live_local_measurement_can_authorize_delivery(self):
        past = measure(self.root, "west", suffix=".prior")
        contrary, _ = measure(self.root, "north")
        contrary.update(claim="west", project_version="v0")
        record(self.db, self.old, 3, [*past, contrary])
        bindings = self.options["policy"]["bindings"]
        west = next(b for b in bindings if b["experiment"] == "test.west")
        bindings.append(dict(west, task_id=self.old))
        rev = record(self.db, self.key, 3, measure(self.root, "north") + measure(self.root, "south"))
        before = snapshot(self.db.path)
        self.assertFalse(self.db.select(self.old, ["west"], strict=True, **TARGET)["included"])
        self.assertFalse(self.db.select(self.key, ["west"], strict=True, **TARGET)["included"])
        self.reject(rev)
        advice = self.db.recommend(self.key, **self.options, direct_confirmation=True)
        self.assertEqual(snapshot(self.db.path), before)
        self.assertEqual((advice["reason"], advice["recommended"], advice.get("required_outcome")),
                         ("direct_observation_required", "test.west", "on"))
        self.assertFalse(advice["verified"])
        self.assertNotIn("confirmed_by", advice)
        self.assertEqual(advice["ranked"][0]["estimate"], "2/3")
        rev = record(self.db, self.key, rev, measure(self.root, "west"))
        confirmed = self.db.recommend(self.key, **self.options, direct_confirmation=True)
        self.assertEqual(confirmed["reason"], "already_confirmed")
        self.assertEqual(confirmed["confirmed_by"]["evidence_id"], "sample.west")
        self.assertTrue(self.db.select(self.key, ["west"], strict=True, **TARGET)["included"])
        self.reject(rev - 1)
        with patch("continuum_next.store.time.time", return_value=self.db.get_task(self.key)["lease_until"]):
            self.reject(rev)
        (self.root / "west").write_bytes(b"0")
        self.reject(rev)
        (self.root / "west").write_bytes(b"1")
        self.assertEqual(self.finish(rev)["completion"], "verified")


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
class HistoricalTransports(InterfaceFixture, unittest.IsolatedAsyncioTestCase):
    async def same(self, options, *, stale=False):
        self.policy_file.write_bytes(canonical(options["policy"]).encode())
        before = snapshot(self.db.path)
        cli = await asyncio.to_thread(self.cli, options)
        mcp = await self.client.call_tool("continuum_recommend", dict(task_id=self.key, **options))
        if stale:
            with self.assertRaisesRegex(ValueError, "snapshot"):
                self.db.recommend(self.key, **options)
            self.assertIn(cli.returncode, (2, 3))
            self.assertTrue(mcp.is_error)
            self.assertEqual(snapshot(self.db.path), before)
            return
        expected = self.db.recommend(self.key, **options)
        self.assertEqual(cli.returncode, 0, cli.stderr)
        self.assertFalse(mcp.is_error)
        self.assertEqual(json.loads(cli.stdout), expected)
        self.assertEqual(mcp.structured_content, expected)
        self.assertLessEqual(len(canonical(expected).encode()), 24576)
        self.assertEqual(snapshot(self.db.path), before)
        return expected

    async def pages(self, goal):
        options = dict(self.options, objective=goal)
        first = page = await self.same(options)
        self.assertIsNotNone(first["next_offset"])
        observations = []
        while True:
            observations.extend(page["observations"])
            self.assertEqual(page["snapshot"], first["snapshot"])
            self.assertEqual(page["recommended"], first["recommended"])
            if page["next_offset"] is None:
                break
            self.assertGreater(page["next_offset"], page["offset"])
            page = await self.same(dict(options, snapshot=first["snapshot"], offset=page["next_offset"]))
        expected = "test.south" if goal == "note_rank" else "test.north"
        self.assertEqual((first["recommended"], first["reason"]), (expected, "ranked"))
        self.assertEqual(first["history_effect"], dict(without_attempts="test.north",
                         choice_changed=expected == "test.south", excluded_by_attempts=[], skipped_as_repeat=[]))
        self.assertEqual({r["id"]: r["estimate"] for r in first["ranked"]},
                         {"test.north": "1/2", "test.south": "2/3", "test.west": "1/2"})
        self.assertEqual([r["attempt"] for r in observations],
                         ["trial.south", *(f"sample.{i}" for i in range(64)), "trial.south.earlier"])
        self.assertEqual([(r["reason"], r["used"]) for r in observations],
                         [("duplicate_source", False)] * 64 + [("counted", True), ("version_changed", False)])

    async def test_history_pages_and_invalidation(self):
        from mcp import Client, StdioServerParameters

        rev = self.history(repeat=64)
        design = next(p for p in experiments() if p["id"] == "test.south")
        design.update(id="south.earlier", version="v0")
        proof, trial = measure(self.root, "south", suffix=".earlier")
        proof["project_version"] = "v0"
        trial.update(experiment=design["id"], version="v0")
        rev = record(self.db, self.old, rev, [design, proof, trial])
        links = self.options["policy"]["bindings"]
        links.append(dict(links[-1], experiment=design["id"]))
        params = StdioServerParameters(command=sys.executable, args=[*self.argv, "serve"])
        async with Client(params, mode="legacy", read_timeout_seconds=45) as self.client:
            for goal in ("score", "one_probe", "note_rank"):
                with self.subTest(goal=goal):
                    await self.pages(goal)
            first = await self.same(self.options)
            resume = dict(self.options, snapshot=first["snapshot"], offset=first["next_offset"])
            narrower = dict(self.options["policy"], bindings=links[:-1])
            await self.same(dict(resume, policy=narrower), stale=True)
            await self.same(dict(resume, max_cost=2), stale=True)
            (self.root / "archive").write_bytes(b"0")
            await self.same(resume, stale=True)
            self.assertEqual((await self.same(self.options))["recommended"], "test.north")
            (self.root / "archive").write_bytes(b"1")
            local, _ = measure(self.root, "south", suffix=".here")
            record(self.db, self.old, rev, [local])
            await self.same(resume, stale=True)
            veto = await self.same(self.options)
            self.assertEqual(veto["head"], first["head"])
            self.assertEqual((veto["recommended"], veto["reason"]), (None, "conflicting_evidence"))
