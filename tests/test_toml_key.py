"""Применимость утверждений об отдельных значениях TOML в рабочей копии."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from continuum_next import ConflictError, Store, toml_key
from continuum_next.display import render_impact
from continuum_next.ledger import canonical
from continuum_next.watch import Watch


def spec(*parts, **options):
    return dict(kind="toml_key", path="pyproject.toml", key=list(parts), source="python", conditions="local") | options


class TomlKeyWatch(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.path = self.root / "pyproject.toml"
        self.path.write_bytes(b'[project]\nrequires-python = ">=3.11"\n')

    def watch(self, *sources):
        return Watch.preview(self.root, dict(workspace="lab", sources=list(sources)))

    def test_validate_key_and_detect_profile_changes(self):
        for key in (None, [], "project.version", ["project", 0], ["a" * 499, "b"], [".env"]):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.watch(spec(key=key))
        for source in (spec("a", path="../a.toml"), spec("a", kind="file"), spec("a", pointer="/a")):
            with self.assertRaises(ValueError):
                self.watch(source)
        source = spec("project", "requires-python")
        watch = self.watch(source)
        source["key"][1] = "version"
        watch.sources = json.loads(canonical(watch.sources))
        self.assertEqual(watch.observe()[0]["state"], "measured")
        watch.sources[0]["key"][1] = "version"
        with self.assertRaisesRegex(ValueError, "profile changed"):
            watch.observe()

    def test_segments_are_literal_and_the_address_is_part_of_the_digest(self):
        self.path.write_bytes('["a.b"]\n" ключ " = 1\n"" = 1\n[a.b]\n" ключ " = 1\n'.encode())
        (self.root / "other.toml").write_bytes(self.path.read_bytes())
        signals = self.watch(
            spec("a.b", " ключ "), spec("a", "b", " ключ ", source="nested"),
            spec("a.b", "", source="empty"), spec("a.b", " ключ ", conditions="ci"),
            spec("a.b", " ключ ", source="copy", path="other.toml"),
            spec("a.b", "ключ", source="trimmed"), spec("A.b", "", source="case"),
        ).observe()
        self.assertEqual(len({s["observed"]["sha256"] for s in signals[:5]}), 5)
        self.assertEqual([s["reason"] for s in signals[5:]], ["key_missing"] * 2)

    def test_compare_decoded_types_and_ordered_lists(self):
        watch = self.watch(spec("x"))

        def digest(value):
            self.path.write_bytes(f"x = {value}".encode())
            return watch.observe()[0]["observed"]["sha256"]

        values = ["true", "1", '"1"', '["1"]', "[]", '["a","b"]', '["b","a"]', '["a","b","b"]',
                  str(-(2**63)), str(2**63 - 1)]
        self.assertEqual(len({digest(value) for value in values}), len(values))
        self.assertEqual(digest("1"), digest("0x01"))
        self.assertEqual(digest("'ab'"), digest(r'"a\u0062"'))
        self.assertEqual(digest('["a", "b"]'), digest("[\n'a', # note\n'b',\n]"))

    def test_unsupported_values_and_invalid_documents(self):
        watch = self.watch(spec("x"), spec("ok", source="valid"))
        for value in ("1.0", "nan", "2026-01-01", "[1]", '["x", true]', '[["x"]]', "{a=1}", str(2**63)):
            self.path.write_bytes(f"x = {value}\nok = true".encode())
            bad, good = watch.observe()
            self.assertEqual((bad["reason"], good["state"]), ("unsupported_value", "measured"))
            self.assertNotIn("observed", bad)
        for raw in (b"[", b"ok=1\nok=2", b"\xff", b"x=" + b"[" * 3000):
            self.path.write_bytes(raw)
            for signal in watch.observe():
                self.assertEqual((signal["state"], signal["reason"]), ("unavailable", "invalid_toml"))
                self.assertNotIn("observed", signal)
        self.path.write_bytes(b"#" * (toml_key.MAX_BYTES + 1))
        self.assertEqual(watch.observe()[0]["reason"], "file_too_large")
        self.path.unlink()
        self.assertEqual(watch.observe()[0]["reason"], "file_unavailable")

    def test_shared_snapshot_and_cache_recheck_the_bytes(self):
        stamp = self.path.stat().st_mtime_ns
        watch = self.watch(spec("project", "requires-python"), spec("project", "other", source="other"),
                           dict(kind="file", path=self.path.name, source="raw", conditions="local"))
        first, missing, whole = watch.observe()
        self.assertEqual(watch.stats, dict(physical_reads=1, parses=1, cache_hits=0, fragments=2))
        self.assertEqual(first["file_sha256"], whole["observed"]["sha256"])
        self.assertEqual(missing["reason"], "key_missing")
        self.assertNotIn(">=3.11", canonical(first))
        initial = first["observed"].copy()
        first["observed"].clear()
        self.assertEqual(watch.observe()[0]["observed"], initial)
        self.assertEqual(watch.stats, dict(physical_reads=1, parses=0, cache_hits=1, fragments=2))
        self.path.write_bytes(self.path.read_bytes().replace(b"3.11", b"3.12"))
        os.utime(self.path, ns=(stamp, stamp))
        self.assertNotEqual(watch.observe()[0]["observed"], initial)

    def test_rule_and_claim_follow_the_selected_value_across_revisions(self):
        profile = self.root / "watch.json"
        manifest = dict(workspace="lab", sources=[spec("project", "requires-python")])
        profile.write_bytes(canonical(manifest).encode())
        store = Store(self.root / "test.db", watch=profile, actor="reader", strict=True)
        identity = store.scan()["signals"][0]["observed"]
        task = store.create_task("Python", "Read metadata", "Check", version="v1", complete_basis=True)["id"]
        store.claim_task(task, expected_revision=1)
        entries = [
            dict(kind="claim", id="runtime", text="Requires Python >=3.11"),
            dict(kind="evidence", id="proof", claim="runtime", stance="supports", text="Read requires-python",
                 source="python", conditions="local", **identity),
        ]
        store.finish_task(task, "Checked", expected_revision=2, entries=entries, conclusions=["runtime"])
        rule = store.publish_rule("runtime.python", "Requires Python >=3.11", kind="constraint", scope="project",
                                  reason="Review", source="python", conditions="local", expected_revision=0,
                                  origin_task=task, origin_evidence="proof", **identity)
        target = dict(conditions="local", version="v2")

        def check(action):
            response = store.context(task_id=task, limit=1, for_use=True, **target)
            claim, = response["matches"][0]["claims"]
            self.assertEqual(claim["action"], action)
            self.assertEqual("text" in claim, action == "use")
            self.assertEqual(store.project_rules(**target)["rules"][0]["usable"], action == "use")

        self.path.write_bytes(b"project.requires-python = '>=3.11'\nproject.version = '2'")
        check("use")
        self.assertEqual(store.scan()["affected_tasks"], 0)
        self.path.write_bytes(b"project.requires-python = '>=3.12'")
        check("recheck")
        plan = store.scan()
        self.assertEqual({row["task_id"] for row in plan["tasks"]}, {task, rule["id"]})
        for raw in (b"[project]", b"project.requires-python = 3.11", b"project."):
            self.path.write_bytes(raw)
            check("recheck")
            with self.assertRaises(ConflictError):
                store.scan(confirm=plan["digest"])
        self.assertIn("invalid_toml", render_impact(store.scan()))
        self.path.write_bytes(b"project.requires-python = '>=3.12'")
        self.assertEqual(store.scan(confirm=plan["digest"])["affected_tasks"], 2)
        self.assertEqual(store.scan(confirm=plan["digest"])["status"], "repeated")
        self.assertEqual(store.handoff(task, revision=3)["claims"][0]["state"], "supported")
        self.assertEqual(store.handoff(task)["claims"][0]["state"], "stale")
