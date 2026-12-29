"""Адрес, тип значения и применение наблюдений JSON в памяти проекта."""
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import ConflictError, Store, json_pointer
from continuum_next.display import render_impact
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project
from continuum_next.watch import Watch, changes
from test_global_memory import bind


def spec(pointer="/engines/node", **options):
    return dict(kind="json_pointer", path="package.json", source="node", pointer=pointer, conditions="local") | options


class JsonPointerWatch(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.path = self.root / "package.json"
        self.path.write_bytes(b'{"engines":{"node":">=20"},"version":"1"}')

    def watch(self, *sources):
        return Watch.preview(self.root, dict(workspace="lab", sources=list(sources) or [spec()]))

    def test_validate_only_the_approved_address(self):
        for pointer in (None, 0, [], "#/foo", "a", " /a", "/bad~", "/~2", "/~~1", "/" + "a" * 500):
            with self.subTest(pointer=pointer), self.assertRaises(ValueError):
                self.watch(spec(pointer))
        for row in (spec(kind="file"), spec(path=".env.json"), spec(path="../other"), spec(extra="x")):
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.watch(row)
        watch = self.watch()
        watch.sources[0]["pointer"] = "/version"
        with self.assertRaisesRegex(ValueError, "profile changed"):
            watch.observe()

    def test_exact_tokens_arrays_and_root(self):
        self.path.write_bytes(canonical({"": True, "ключ ": False, "a/b": {"~1": [None]}, "01": 1}).encode())
        pointers = ["/", "/ключ ", "/a~1b/~01/0", "/01", "/ключ", "/a~1b/~01", ""]
        pointers.extend("/a~1b/~01/" + token for token in ("01", "-", "+0", "٠", "1", "9" * 450))
        rows = self.watch(*(spec(p, source=str(i)) for i, p in enumerate(pointers))).observe()
        self.assertEqual([r.get("reason") for r in rows],
                         [None] * 4 + ["pointer_missing", "expected_scalar", "expected_scalar"] + ["pointer_missing"] * 6)
        self.assertEqual(len(changes(rows)), 4)
        self.path.write_bytes(b'null')
        self.assertEqual(self.watch(spec("")).observe()[0]["state"], "measured")

    def test_type_number_spelling_and_container_are_part_of_the_identity(self):
        watch = self.watch(spec("/0"))
        values = ["null", "true", "false", '"1"', "1", "1.0", "1e0", "-0", "0",
                  "1.00000000000000000001", "1.00000000000000000002"]
        digests = set()
        for value in values:
            for body in ("[" + value + "]", '{"0":' + value + "}"):
                self.path.write_bytes(body.encode())
                digests.add(watch.observe()[0]["observed"]["sha256"])
        self.assertEqual(len(digests), 2 * len(values))

    def test_same_value_keeps_identity_only_at_the_same_address(self):
        watch = self.watch()
        first, = watch.observe()
        self.path.write_bytes(b'\xef\xbb\xbf{ "engines": {"node":"\\u003e=20", "other":">=20"} }')
        current, = watch.observe()
        self.assertEqual(first["observed"], current["observed"])
        self.assertNotEqual(first["file_sha256"], current["file_sha256"])
        self.assertNotIn(">=20", canonical(current))
        (self.root / "other.json").write_bytes(self.path.read_bytes())
        rows = self.watch(spec(), spec("/engines/other", source="other"), spec(conditions="ci"),
                          spec(path="other.json", source="copy")).observe()
        self.assertEqual(len({r["observed"]["sha256"] for r in rows}), 4)

    def test_invalid_or_unreadable_document_never_reuses_an_observation(self):
        watch = self.watch()
        watch.observe()
        for bad in (b'{', b'{"a":1,"\\u0061":2}', b'{"a":NaN}', b'[Infinity]', b'\xff', b'[' * 3000):
            with self.subTest(bad=bad[:32]):
                self.path.write_bytes(bad)
                signal, = watch.observe()
                self.assertEqual((signal["state"], signal["reason"]), ("unavailable", "invalid_json"))
                self.assertNotIn("observed", signal)
        self.path.write_bytes(b'{"engines":{"node":1},"bad":"\\ud800"}')
        good, bad = self.watch(spec(), spec("/bad", source="bad")).observe()
        self.assertEqual(good, watch.observe()[0])
        self.assertEqual((good["state"], bad["reason"]), ("measured", "invalid_text"))
        with patch.object(json_pointer, "MAX_BYTES", 1):
            self.assertEqual(watch.observe()[0]["reason"], "file_too_large")
        self.path.unlink()
        self.assertEqual(watch.observe()[0]["reason"], "file_unavailable")

    def test_one_snapshot_across_many_fields_and_file_with_identical_mtime(self):
        original = canonical({str(i): i for i in range(96)}).encode()
        self.path.write_bytes(original)
        stamp = self.path.stat().st_mtime_ns
        watch = self.watch(*(spec(f"/{i}", source=f"field{i}") for i in range(96)),
                           dict(kind="file", path=self.path.name, source="raw", conditions="local"))
        first = watch.observe()
        self.assertEqual(watch.stats, dict(physical_reads=1, parses=1, cache_hits=0, fragments=96))
        self.assertEqual(first, watch.observe())
        self.assertEqual(watch.stats, dict(physical_reads=1, parses=0, cache_hits=1, fragments=96))
        self.path.write_bytes(original.replace(b'"1":1,', b'"1":2,'))
        os.utime(self.path, ns=(stamp, stamp))
        second = watch.observe()
        self.assertEqual({row["file_sha256"] for row in second[:-1]}, {second[-1]["observed"]["sha256"]})
        self.assertEqual([i for i in range(97) if first[i]["observed"] != second[i]["observed"]], [1, 96])

    def test_openapi_and_pointer_share_file_bytes_and_keep_their_own_limits(self):
        from test_cn_openapi import spec as api_spec

        self.path.write_bytes(b'{"openapi":"3.1.0","paths":{}}')
        watch = self.watch(api_spec(path=self.path.name), spec("/openapi"))
        api, value = watch.observe()
        self.assertEqual(watch.stats["physical_reads"], 1)
        self.assertEqual(api["file_sha256"], value["file_sha256"])
        self.assertEqual((api["reason"], value["state"]), ("route_missing", "measured"))
        with patch.object(json_pointer, "MAX_BYTES", 1):
            current, value = watch.observe()
        self.assertEqual(current, api)
        self.assertEqual(value["reason"], "file_too_large")

    def test_project_recall_is_independent_of_edits_to_a_previous_scan_response(self):
        home = self.root / "profile"
        project = resolve_project(self.root, home)
        raw = canonical(dict(workspace=project.workspace, sources=[spec()])).encode()
        binding = bind(home, project.identity, watch_sha256=sha256(raw).hexdigest())
        binding.with_suffix(".watch.json").write_bytes(raw)
        store = ProjectStore(resolve_project(self.root, home), strict=True)
        initial = store.scan(project.workspace)["signals"][0]["observed"]
        store.remember("Node", text="Node 20", source="node", observation=">=20", sha256_hex=initial["sha256"],
                       project_version="v1", conditions="local", complete_basis=True)

        def action():
            cards = store.recall("Node", version="v2", conditions="local")["current"]["matches"]
            return cards[0]["claims"][0]["action"]

        self.path.write_bytes(b'{"engines":{"node":">=20"}}')
        self.assertEqual(action(), "use")
        self.path.write_bytes(b'{"engines":{"node":">=22"}}')
        for _ in range(2):
            scan = store.scan(project.workspace)
            scan["signals"][0]["observed"].update(initial)
            self.assertEqual(action(), "recheck")

    def test_rule_and_claim_follow_only_the_selected_value(self):
        profile = self.root / "watch.json"
        profile.write_bytes(canonical(dict(workspace="lab", sources=[spec()])).encode())
        store = Store(self.root / "lab.db", actor="writer", watch=profile, strict=True)
        identity = store.scan()["signals"][0]["observed"]
        task = store.create_task("Node", "Check", "Read", version="v1", complete_basis=True)["id"]
        store.claim_task(task, expected_revision=1)
        entries = [
            dict(kind="claim", id="engine", text="Declared runtime"),
            dict(kind="evidence", id="proof", claim="engine", stance="supports", text="Observed engine",
                 source="node", conditions="local", **identity),
        ]
        store.finish_task(task, "Checked", expected_revision=2, entries=entries, conclusions=["engine"])
        rule = store.publish_rule("runtime.node", "Runtime", kind="constraint", scope="project", reason="Review",
                                  source="node", conditions="local", expected_revision=0, origin_task=task,
                                  origin_evidence="proof", **identity)
        baseline = store.audit()

        def check(action):
            target = dict(conditions="local", version="v2")
            options = dict(task_id=task, for_use=True, limit=1, **target)
            result = store.context(**options)
            self.assertEqual(store.context(full_scan=True, **options), result)
            self.assertEqual(result["matches"][0]["claims"][0]["action"], action)
            self.assertEqual(store.project_rules(**target)["rules"][0]["usable"], action == "use")

        self.path.write_bytes(b'{"engines":{"node":">=20"},"version":"2"}')
        check("use")
        self.assertEqual(store.scan()["affected_tasks"], 0)
        self.path.write_bytes(b'{"engines":{"node":20}}')
        check("recheck")
        plan = store.scan()
        self.assertEqual({row["task_id"] for row in plan["tasks"]}, {task, rule["id"]})
        self.path.write_bytes(b'{"engines":{}}')
        check("recheck")
        self.assertIn("pointer_missing", render_impact(store.scan()))
        with self.assertRaises(ConflictError):
            store.scan(confirm=plan["digest"])
        self.assertEqual(store.audit(), baseline)
        self.path.write_bytes(b'{"engines":{"node":20}}')
        self.assertEqual(store.scan(confirm=plan["digest"])["affected_tasks"], 2)
        self.assertEqual(store.scan(confirm=plan["digest"])["status"], "repeated")
        self.assertEqual(store.handoff(task, revision=3)["claims"][0]["state"], "supported")
        self.assertEqual(store.handoff(task)["claims"][0]["state"], "stale")
