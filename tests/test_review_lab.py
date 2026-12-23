"""Применение оснований в выборках и пересмотрах."""
import json
from pathlib import Path
import tempfile
import unittest

from continuum_next import ConflictError, Store
from continuum_next.watch import Watch


def observation(key, claim, env, **kwargs):
    return dict(kind="evidence", id=key, source=key, claim=claim, stance="supports",
                text="measured", version="src", conditions=env, **kwargs)


class Selection(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.store = Store(Path(scratch.name) / "state.db", actor="tester")
        self.key = self.store.create_task("SLA", "test", "measure", version="v1")["id"]
        self.store.claim_task(self.key, expected_revision=1)

    def test_only_shared_environments_reach_transitive_basis(self):
        entries = [
            dict(kind="claim", id="A", text="calibration"),
            observation("a1", "A", "prod"), observation("a2", "A", "dev"), observation("a3", "A", "qa"),
            dict(kind="claim", id="B", text="probe", requires=["A"]),
            observation("b1", "B", "prod"), observation("b2", "B", "dev"),
            dict(kind="claim", id="C", text="first", requires=["B"]), observation("c", "C", "prod"),
            dict(kind="claim", id="D", text="second", requires=["A"]), observation("d", "D", "dev"),
        ]
        self.store.checkpoint_task(self.key, "more", "paired", expected_revision=2, entries=entries)
        for ids, expected in ((["C"], ["prod"]), (["D", "C"], ["prod", "dev"])):
            result = self.store.select(self.key, ids)
            a, b = result["basis"]
            self.assertEqual([e["conditions"] for e in a["evidence"]], expected)
            self.assertEqual([e["id"] for e in b["evidence"]], ["b1"])
            self.assertEqual([e["id"] for e in b["inapplicable"]], ["b2"])
        diagnostic = self.store.select(self.key, ["C"], conditions="dev")
        self.assertEqual(diagnostic["basis"][0]["evidence"][0]["id"], "a2")


class Dependency(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        manifest = self.root / "watch.json"
        spec = dict(kind="dependency", source="client", path="requirements.txt",
                    conditions="local", package="demo-lib")
        manifest.write_text(json.dumps(dict(workspace="lab", sources=[spec])), encoding="utf-8")
        self.watch = Watch(manifest)

    def test_conflicting_requirement_is_not_a_pin(self):
        for other, expected in (("demo_lib>=2", "unavailable"), ("Demo.Lib[extra]==2", "unavailable"),
                                ("demo-lib==2 ; python_version>'3'", "unavailable"),
                                ("demo-lib==1 # duplicate", "measured"), ("demo-lib-core>=2", "measured"),
                                ("# demo.lib==2", "measured")):
            with self.subTest(other=other):
                (self.root / "requirements.txt").write_text("demo-lib==1\n" + other, encoding="utf-8")
                self.assertEqual(self.watch.observe()[0]["state"], expected)

    def test_ambiguous_pin_rechecks_without_retirement(self):
        path = self.root / "requirements.txt"
        path.write_text("demo-lib==1", encoding="utf-8")
        store = Store(self.root / "state.db", watch=self.root / "watch.json", actor="tester")
        store.publish_rule("client", "use client", kind="business", scope="demo", reason="tested",
                           source="client", conditions="local", version="1", project_version="v1",
                           expected_revision=0)
        baseline = store.audit()
        for content, current, affected in (("1", True, 0), ("1\ndemo-lib>=2", False, 0),
                                           ("1", True, 0), ("2", False, 1)):
            with self.subTest(content=content):
                path.write_text("demo-lib==" + content, encoding="utf-8")
                preview = store.scan()
                self.assertEqual(preview["affected_tasks"], affected)
                rule, = store.project_rules(conditions="local", version="v1")["rules"]
                self.assertEqual((rule["current"], rule["usable"]), (current, current))
                self.assertEqual(store.audit(), baseline)

    def test_return_preserves_measurement_binding(self):
        manifest = self.root / "watch.json"
        path = self.root / "requirements.txt"
        path.write_text("demo-lib==1", encoding="utf-8")
        db = self.root / "state.db"
        store = Store(db, watch=manifest, actor="tester")
        store.publish_rule("client", "use client", kind="business", scope="demo", reason="tested",
                           source="client", conditions="local", version="1", project_version="v1",
                           expected_revision=0)
        path.write_text("demo-lib==2", encoding="utf-8")
        store.scan(confirm=store.scan()["digest"])
        path.write_text("demo-lib==1", encoding="utf-8")
        preview = store.scan()
        self.assertEqual(preview["watch"]["restorations"], 1)

        # Второй файл даёт те же значения, но оператор изменил источник измерения.
        (self.root / "alternate.txt").write_bytes(path.read_bytes())
        spec = json.loads(manifest.read_text(encoding="utf-8"))
        spec["sources"][0]["path"] = "alternate.txt"
        manifest.write_text(json.dumps(spec), encoding="utf-8")
        other = Store(db, watch=manifest, actor="tester")
        self.assertEqual(other.scan()["changes"], preview["changes"])
        before = store.audit()
        with self.assertRaises(ConflictError):
            other.scan(confirm=preview["digest"])
        self.assertEqual(before, store.audit())
        self.assertRegex(preview["measurements"], r"^[a-f0-9]{64}$")
        change = dict(source="client", conditions="local", version="1", reason="returned")
        self.assertNotIn("measurements", store.impact(**change))
        for status in ("applied", "repeated"):
            self.assertEqual(store.scan(confirm=preview["digest"])["status"], status)

    def test_batch_return_tracks_even_unavailable_manifest_entries(self):
        manifest = self.root / "watch.json"
        selected = ("alpha", "beta")
        sources = [dict(kind="dependency", source=name, path="requirements.txt",
                        conditions="local", package=name) for name in selected]
        sources.append(dict(kind="file", source="other", path="absent", conditions="local"))
        manifest.write_text(json.dumps(dict(workspace="lab", sources=sources)), encoding="utf-8")
        path = self.root / "requirements.txt"
        path.write_text("alpha==1\nbeta==1", encoding="utf-8")
        db = self.root / "state.db"
        store = Store(db, watch=manifest, actor="tester")
        for name in selected:
            store.publish_rule(name, "use package", kind="business", scope="demo", reason="tested",
                               source=name, conditions="local", version="1", project_version="v1",
                               expected_revision=0)
        path.write_text("alpha==2\nbeta==2", encoding="utf-8")
        store.scan(confirm=store.scan()["digest"])
        path.write_text("alpha==1\nbeta==1", encoding="utf-8")
        preview = store.scan()
        self.assertEqual(preview["watch"]["restorations"], 2)
        context = store.context("package", for_use=True)
        self.assertEqual(len(context["matches"]), 2)
        self.assertEqual(context, store.context("package", full_scan=True, for_use=True))
        before = store.audit()
        sources[-1]["path"] = "also-absent"
        manifest.write_text(json.dumps(dict(workspace="lab", sources=sources)), encoding="utf-8")
        other = Store(db, watch=manifest, actor="tester")
        self.assertEqual(preview["signals"], other.scan()["signals"])
        with self.assertRaises(ConflictError):
            other.scan(confirm=preview["digest"])
        self.assertEqual(store.audit(), before)
        self.assertEqual(store.scan(confirm=preview["digest"])["status"], "applied")
        self.assertFalse(store.scan()["watch"]["pending"])
        rules = store.project_rules(version="v1", conditions="local")["rules"]
        self.assertEqual([r["usable"] for r in rules], [False, False])
