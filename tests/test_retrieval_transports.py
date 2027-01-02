"""Строгий CLI и MCP stdio: тот же выбор основания и цели, что в Python."""
import asyncio
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import continuum_next
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project
from test_global_memory import bind


METHOD = "Meter.readings()"
SOURCE = "src/meter.cjs"
GUIDE = "guide/Meter version 7 журнал.md"
TARGET = dict(version="v8", conditions="west/lab")


class RetrievalTransports(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.app, home = root / "app", root / "profile"
        source = self.app / SOURCE
        source.parent.mkdir(parents=True)
        source.write_bytes(b"class Meter { static readings() { return this.samples.filter(s => s.valid) } }\n")
        project = resolve_project(self.app, home)
        self.ws = project.workspace
        spec = dict(kind="file", path=SOURCE, source=SOURCE, conditions=TARGET["conditions"])
        manifest = json.dumps(dict(workspace=self.ws, sources=[spec])).encode()
        bind(home, project.identity, watch_sha256=sha256(manifest).hexdigest()).with_suffix(
            ".watch.json").write_bytes(manifest)
        self.store = ProjectStore(resolve_project(self.app, home), actor="qa", strict=True)
        self.args = ["-B", "-P", "-X", "utf8", "-m", "continuum_next", "--strict", "--auto", "--home", str(home)]
        self.env = dict(PYTHONPATH=str(Path(continuum_next.__file__).resolve().parents[1]), PYTHONUTF8="1")

        # Новая задача содержит только опровержение, ID вывода совпадает с прежним.
        def measurement(stance, text):
            key = self.store.create_task(METHOD, "Monitor", "Check", self.ws, version=TARGET["version"])["id"]
            self.store.claim_task(key, self.ws, expected_revision=1)
            self.store.checkpoint_task(key, "Check", "Measured", self.ws, expected_revision=2, entries=[
                dict(kind="claim", id="size", text=METHOD + " always returns 5 samples"),
                dict(kind="evidence", id="reading", claim="size", text=text, stance=stance, source=SOURCE,
                     conditions=TARGET["conditions"], sha256=sha256(source.read_bytes()).hexdigest())])
            return key

        measurement("supports", METHOD + " returned 5 samples")
        self.disputed = measurement("contradicts", "assert.ok(samples.length === 4)")
        self.note = self.store.remember("Reservoir capacity", "41 litres", observation="Reservoir capacity measured",
                                        source=GUIDE, conditions=TARGET["conditions"], version="meter",
                                        project_version=TARGET["version"])["task_id"]

    async def test_strict_cli(self):
        async def call(name, fields, extra, error):
            command = [sys.executable, *self.args, "--json", name.replace("_", "-"), fields["query"],
                       "--version", fields["version"], "--conditions", fields["conditions"], *extra]
            raw = await asyncio.to_thread(subprocess.run, command, cwd=self.app, env={**os.environ, **self.env},
                                          capture_output=True, encoding="utf-8", timeout=30)
            self.assertEqual(raw.returncode, 2 if error else 0, raw.stderr)
            if error:
                self.assertEqual(raw.stdout, "")
                self.assertEqual(raw.stderr.strip(), "ValueError: " + error)
                return
            return json.loads(raw.stdout)

        await self.check_reads(call)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    async def test_strict_stdio(self):
        from mcp import Client, StdioServerParameters

        async def call(name, fields, _extra, error):
            reply = await client.call_tool("continuum_" + name, fields)
            self.assertEqual(bool(reply.is_error), bool(error), str(reply.content)[:350])
            if error:
                self.assertIsNone(reply.structured_content)
                message, = reply.content
                self.assertEqual(message.text, f"Error executing tool continuum_{name}: {error}")
            return reply.structured_content

        server = StdioServerParameters(command=sys.executable, args=[*self.args, "serve"], cwd=self.app, env=self.env)
        async with Client(server, mode="legacy", read_timeout_seconds=45) as client:
            await self.check_reads(call)

    async def check_reads(self, call):
        async def read(name, fields, *extra, error=None):
            options = dict(TARGET, **fields)
            actual = await call(name, options, extra, error)
            if name != "recall":
                options["workspace"] = self.ws
            if error:
                with self.assertRaises(ValueError) as raised:
                    self.store.retrieve(**options)
                self.assertEqual(str(raised.exception), error)
                return
            self.assertEqual(actual, getattr(self.store, name)(**options))
            return actual

        await self.check_counterevidence(read)
        await self.check_targets(read)

    async def check_counterevidence(self, read):
        for name, fields, flags in (
            ("context", dict(for_use=True, semantic=True), ["--for-use", "--semantic"]),
            ("recall", dict(include_archive=False), ["--no-archive"]),
        ):
            with self.subTest(name=name):
                search = dict(query=METHOD, limit=1, explain=True, strict=True,
                              require_origin=True, require_match=True, **fields)
                packet = await read(name, search, "--limit", "1", "--explain",
                                    "--require-origin", "--require-match", *flags)
                card, = packet.get("current", packet)["matches"]
                claim, = card["claims"]
                self.assertEqual((claim["action"], card["task_id"]), ("recheck", self.disputed))
                self.assertIn("contested", claim["reasons"])

        for target_only in (False, True):
            with self.subTest(target_only=target_only):
                flags = ["--target-only"] if target_only else []
                step = await read("next_step", dict(query=METHOD, target_only=target_only, explain=True),
                                  "--explain", *flags)
                self.assertFalse(step["decisions"])
                self.assertEqual(step["task"]["task_id"], self.disputed)
                warning, = step["warnings"]
                self.assertEqual((warning["action"], warning["claim"], warning["basis"]["id"]),
                                 ("recheck", "size", "reading"))
                self.assertIn("contested", warning["reasons"])
                reason = step["explanation"]
                self.assertEqual((reason["claim"], reason["evidence"], reason["reason"]),
                                 ("size", "reading", "contested"))

        with self.subTest(query=METHOD):
            result = await read("retrieve", dict(query=METHOD))
            self.assertEqual((result["route"], result["status"]), ("next_step", "blocked"))
            self.assertEqual(result["result"]["task"]["task_id"], self.disputed)

    async def check_targets(self, read):
        for label, route, conflict in (("условия prod...", "select", ["conditions", "query"]),
                                       ("version=3.4.5-rc.2+cal.87", "recall", ["query", "version"]),
                                       ("env=east/lab", "recall", ["conditions", "query"])):
            fields = dict(query="Reservoir capacity, " + label)
            flags = []
            if route == "select":
                fields.update(task_id=self.note, claim_ids=["note"])
                flags = ["--task", self.note, "--claim", "note"]
            with self.subTest(label=label, mode="auto"):
                result = await read("retrieve", fields, *flags)
                self.assertEqual((result["route"], result["status"], result["reason"]),
                                 ("clarify", "needs_input", "conflicting_fields"))
                self.assertEqual(result["conflicts"], conflict)
                self.assertEqual(result["target"]["query"], fields["query"])
                self.assertIsNone(result["result"])
                self.assertIsNone(result["next_page"])
            with self.subTest(label=label, mode=route):
                await read("retrieve", dict(fields, mode=route), "--mode", route, *flags,
                           error=f"incompatible fields for {route}: {', '.join(conflict)}")

        for query, route in (("Reservoir capacity, env=west/lab", "recall"), (GUIDE, "next_step")):
            for mode in ("auto", route):
                with self.subTest(query=query, mode=mode):
                    result = await read("retrieve", dict(query=query, mode=mode), "--mode", mode)
                    self.assertEqual((result["route"], result["status"]), (route, "ok"))
                    packet = result["result"]
                    if route == "recall":
                        card, = packet["current"]["matches"]
                        decision, = card["claims"]
                    else:
                        card = packet["task"]
                        decision, = packet["decisions"]
                    self.assertEqual((card["task_id"], decision["action"], decision["text"]),
                                     (self.note, "use", "41 litres"))
