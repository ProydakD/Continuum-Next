"""Одна и та же история, рекомендации и отказы через Store, CLI и реальный stdio."""
import asyncio
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from continuum_next import ConflictError, Store, planning
from continuum_next.ledger import canonical
from examples.planning_session import TARGET, journal, measure, prepare, record
from test_cn_delivery import snapshot


class InterfaceFixture:
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "station"
        self.key, self.old, policy = prepare(self.root)
        self.watch = self.root / "watch.json"
        self.policy_file = self.root / "policy.json"
        self.db = journal(self.root)
        self.options = dict(**TARGET, objective="note_rank", policy=policy, compare_history=True)
        self.argv = ["-B", "-X", "utf8", "-m", "continuum_next", "--db", str(self.db.path),
                     "--watch", str(self.watch)]

    def cli(self, options, *, plain=False):
        cmd = [sys.executable, *self.argv, *([] if plain else ["--json"]), "recommend", self.key]
        for name, value in options.items():
            flag = "--at" if name == "revision" else "--" + name.replace("_", "-")
            if name == "policy":
                cmd.extend([flag, str(self.policy_file)])
            elif value is True:
                cmd.append(flag)
            elif value is not False:
                cmd.extend([flag, str(value)])
        return subprocess.run(cmd, capture_output=True, timeout=30)

    def history(self, repeat=0):
        evidence, attempt = measure(self.root, "south", archive=True)
        rev = record(self.db, self.old, 3, [evidence, attempt])
        for start in range(0, repeat, 16):
            rows = [dict(attempt, id=f"sample.{i}", result="строка не для вывода")
                    for i in range(start, min(start + 16, repeat))]
            rev = record(self.db, self.old, rev, rows)
        return rev


class PlanningStore(InterfaceFixture, unittest.TestCase):
    def test_legacy_and_explicitly_disabled_are_unchanged(self):
        self.history()
        before = snapshot(self.db.path)
        for objective in ("score", "one_probe"):
            for revision in (None, 3):
                opts = dict(objective=objective, compare_history=True, **TARGET)
                old = planning.recommend(self.db.handoff(self.key, revision=revision), **opts)
                current = self.db.recommend(self.key, revision=revision, direct_confirmation=False, **opts)
                self.assertEqual(current, old)
                self.assertNotIn("snapshot", current)
        self.assertEqual(snapshot(self.db.path), before)

    def test_scoped_live_snapshot_and_profile_identity(self):
        self.history()
        result = self.db.recommend(self.key, **self.options)
        self.assertEqual(result["recommended"], "test.south")
        policy = self.options["policy"]
        before = snapshot(self.db.path)
        for change in (dict(task_id=self.old), dict(workspace="another"),
                       dict(conditions="another"), dict(version="v0")):
            with self.assertRaises(ValueError):
                self.db.recommend(self.key, **(self.options | {"policy": policy | change}))
        with self.assertRaises(PermissionError):
            Store(self.db.path, scope="other").recommend(self.key, **self.options)
        foreign = dict(policy, bindings=[dict(policy["bindings"][0], task_id="f" * 32)])
        with self.assertRaises(KeyError):
            self.db.recommend(self.key, **(self.options | {"policy": foreign}))
        with self.assertRaises(ValueError):
            self.db.recommend(self.key, **self.options, revision=3)
        pin = self.db.handoff(self.key)["watch"]["digest"]
        self.assertEqual(result, self.db.recommend(self.key, **self.options, revision=3, watch_digest=pin))
        with self.assertRaises(ConflictError):
            self.db.recommend(self.key, **self.options, revision=2, watch_digest=pin)
        with self.assertRaises(ConflictError):
            self.db.recommend(self.key, **self.options, revision=3, watch_digest="0" * 64)
        (self.root / "archive").write_bytes(b"0")
        with self.assertRaises(ConflictError):
            self.db.recommend(self.key, **self.options, revision=3, watch_digest=pin)
        fresh = journal(self.root).recommend(self.key, **self.options)
        self.assertEqual(fresh["recommended"], "test.north")
        self.assertEqual(fresh["revision"], result["revision"])
        self.assertFalse(fresh["observations"][0]["used"])
        self.assertNotEqual(fresh["snapshot"], result["snapshot"])
        self.assertEqual(snapshot(self.db.path), before)

    def test_cli_malformed_policy_and_readable_explanation(self):
        self.history()
        before = snapshot(self.db.path)
        text = self.cli(self.options, plain=True)
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn("Первый выбор: test.south", text.stdout.decode())
        self.assertIn("2/3", text.stdout.decode())
        for contents in (b"[]", b'{"a":1,"a":2}', b'{', b' ' * (2 * 1024 * 1024 + 1)):
            self.policy_file.write_bytes(contents)
            result = self.cli(self.options)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(b"Traceback", result.stderr)
        self.assertEqual(snapshot(self.db.path), before)


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
class PlanningTransports(InterfaceFixture, unittest.IsolatedAsyncioTestCase):
    def connect(self):
        from mcp import Client, StdioServerParameters
        params = StdioServerParameters(command=sys.executable, args=[*self.argv, "serve"])
        return Client(params, mode="legacy", read_timeout_seconds=45)

    async def same(self, options, *, rejected=False):
        before = snapshot(self.db.path)
        if rejected:
            with self.assertRaises((ValueError, ConflictError)):
                self.db.recommend(self.key, **options)
        else:
            expected = self.db.recommend(self.key, **options)
        proc = await asyncio.to_thread(self.cli, options)
        response = await self.client.call_tool("continuum_recommend", dict(task_id=self.key, **options))
        self.assertEqual(snapshot(self.db.path), before)
        if rejected:
            self.assertIn(proc.returncode, (2, 3))
            self.assertTrue(response.is_error)
            return
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), expected)
        self.assertFalse(response.is_error, str(response.content)[:500])
        self.assertEqual(response.structured_content, expected)
        return expected

    async def test_history_only_switch_pagination_and_staleness(self):
        async with self.connect() as self.client:
            await self.check_history()

    async def check_history(self):
        start = await self.same(self.options)
        self.assertEqual(start["recommended"], "test.north")
        rev = self.history(repeat=64)
        await self.same(dict(self.options, snapshot=start["snapshot"]), rejected=True)
        answer = await self.same(self.options)
        self.assertEqual(start["head"], answer["head"])
        self.assertEqual(answer["recommended"], "test.south")
        self.assertEqual(answer["ranked"][0]["estimate"], "2/3")
        self.assertEqual(answer["history_effect"]["without_attempts"], "test.north")
        self.assertEqual(answer["totals"]["observations"], 65)
        self.assertIsNotNone(answer["next_offset"])
        observations = []
        page = answer
        while True:
            wire = canonical(page)
            self.assertLessEqual(len(wire.encode()), 24576)
            self.assertNotIn("строка не для вывода", wire)
            self.assertNotIn("Контрольный замер", wire)
            observations.extend(page["observations"])
            if page["next_offset"] is None:
                break
            self.assertGreater(page["next_offset"], page["offset"])
            page = await self.same(dict(self.options, offset=page["next_offset"], snapshot=answer["snapshot"]))
            self.assertEqual(page["recommended"], answer["recommended"])
        self.assertEqual([o["order"] for o in observations], list(range(65)))
        self.assertEqual(sum(r["used"] for r in observations), 1)
        self.assertTrue(observations[-1]["used"])
        resume = dict(self.options, offset=answer["next_offset"], snapshot=answer["snapshot"])
        (self.root / "archive").write_bytes(b"0")
        await self.same(resume, rejected=True)
        stale = await self.same(self.options)
        self.assertEqual(stale["recommended"], "test.north")
        (self.root / "archive").write_bytes(b"1")
        record(self.db, self.old, rev, [dict(kind="withdraw", target="sample.south", reason="отзыв")])
        await self.same(resume, rejected=True)
        self.assertEqual((await self.same(self.options))["recommended"], "test.north")

    async def test_explicit_direct_and_legacy_no_run(self):
        async with self.connect() as self.client:
            await self.check_direct()

    async def check_direct(self):
        record(self.db, self.key, 3, measure(self.root, "north") + measure(self.root, "south"))
        self.assertIsNone((await self.same(dict(TARGET, direct_confirmation=False)))["recommended"])
        options = dict(self.options, direct_confirmation=True)
        direct = await self.same(options)
        self.assertEqual(direct["reason"], "direct_observation_required")
        self.assertFalse(direct["verified"])
        self.assertEqual((await self.same(dict(options, max_seconds=1)))["reason"], "max_seconds")
        pin = self.db.handoff(self.key)["watch"]["digest"]
        pinned = dict(options, revision=4, watch_digest=pin)
        self.assertEqual(await self.same(pinned), direct)
        (self.root / "north").write_bytes(b"1")
        await self.same(pinned, rejected=True)
        stale = await self.same(options)
        self.assertIsNone(stale["recommended"])
        self.assertEqual(stale["reason"], "review_attempt_source")
        self.assertEqual(self.db.get_task(self.key)["revision"], 4)
