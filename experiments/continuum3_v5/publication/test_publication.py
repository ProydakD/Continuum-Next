import json
import lzma
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from . import audit, roster, routes


class ProjectionTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_manifest_binds_file_set_and_bytes(self):
        note = self.root / "note"
        note.write_bytes(b"abc")
        manifest = self.root / "SHA256SUMS"
        manifest.write_text(audit.sha(note) + "  note\n", encoding="utf-8")
        self.assertEqual(audit.verify_data(self.root), 1)
        note.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            audit.verify_data(self.root)
        alien = self.root / "alien"
        alien.touch()
        with self.assertRaisesRegex(ValueError, "missing or extra"):
            audit.verify_data(self.root)

    def test_repeated_id_is_not_a_new_observation(self):
        rows = [dict(key=3), dict(key=2)]
        self.assertEqual(audit.unique(rows, "key"), audit.unique(rows[::-1], "key"))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            audit.unique(rows + rows, "key")

    def test_registration_projection_can_only_hide_balance_note(self):
        private = self.root / "private"
        private.write_bytes(routes.encode(dict(api=dict(owner_hold="private"), trials=11)))
        public = self.root / "prereg.json"
        public.write_bytes(routes.encode(dict(api=dict(owner_hold="omitted"), trials=11)))
        projection = self.root / "prereg.projection.json"
        record = dict(source_sha256=audit.sha(private), published_sha256=audit.sha(public),
                      redacted=["/api/owner_hold"])
        projection.write_bytes(routes.encode(record))
        self.assertEqual(audit.registration_hash(self.root, private), audit.sha(private))
        public.write_bytes(routes.encode(dict(api=dict(owner_hold="omitted"), trials=10)))
        with self.assertRaisesRegex(ValueError, "projection"):
            audit.registration_hash(self.root)
        record["published_sha256"] = audit.sha(public)
        projection.write_bytes(routes.encode(record))
        with self.assertRaisesRegex(ValueError, "study settings changed"):
            audit.registration_hash(self.root, private)

    def test_mirror_order_is_preserved(self):
        models = {"primary": "A", "replication": "B"}
        meta = dict(series="III", models=models, columns=[[r, str(i)] for r in models for i in range(9)],
                    projects=1, assignments=36)
        (self.root / "columns.json").write_bytes(routes.encode(meta))
        first = list(range(18))
        record = ["b0000", "p", "c", first, first[::-1]]
        def write():
            with lzma.open(self.root / "projects.jsonl.xz", "wb") as stream:
                stream.write(routes.encode(record))
        write()
        rows = list(roster.assignments(self.root))
        self.assertEqual(len(set(r["assignment_id"] for r in rows)), 36)
        self.assertEqual(rows[18]["branch"], "8")
        self.assertEqual(rows[18]["world"], "m1")
        record[3][-1] = 0
        write()
        with self.assertRaisesRegex(ValueError, "mirror"):
            list(roster.assignments(self.root))

    def test_restore_rejects_changed_run_and_foreign_receipt(self):
        key = roster.digest(["p", "c", "v", "F:1", 1, "x", "fresh", 3])
        reading = dict(probe="x", status="fresh", reserve=3, receipt=key)
        run = dict(measured=[reading], proposed=dict(basis=key, action="confirm"),
                   executed="confirm", reason="proved")
        row = dict(case="c", project="p", view="v", runs={"F:1": run})
        payload = routes.encode(row) + b"\n"
        lock = self.root / "h.json"
        lock.write_bytes(routes.encode({"p": sha256(payload).hexdigest()}))
        def archive(name, line):
            with ZipFile(self.root / name, "x") as f:
                f.writestr("p.jsonl", line)
        archive("a", payload)
        routes.convert(self.root / "a", lock, self.root / "b", expand=False)
        routes.convert(self.root / "b", lock, self.root / "c", expand=True)
        with ZipFile(self.root / "c") as f:
            self.assertEqual(f.read("p.jsonl"), payload)
        with ZipFile(self.root / "b") as f:
            corrupted = f.read("p.jsonl").replace(b'"reserve":3', b'"reserve":4')
        archive("bad", corrupted)
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            routes.convert(self.root / "bad", lock, self.root / "x", expand=True)
        wrong = json.loads(payload)
        wrong["view"] = "previous"
        with self.assertRaisesRegex(ValueError, "receipt"):
            routes.transform(wrong, expand=False)

    def test_route_archive_keeps_origin_system_not_the_host(self):
        source = self.root / "source.zip"
        packed = self.root / "compact.zip"
        restored = self.root / "restored.zip"
        lock = self.root / "runs.sha256.json"
        hashes = {}
        with ZipFile(source, "x") as archive:
            for project, system in (("a", 0), ("b", 3)):
                entry = ZipInfo(project + ".jsonl")
                entry.create_system = system
                row = dict(project=project, case="c", view="v",
                           runs={"F:1": dict(measured=[], proposed=None)})
                payload = routes.encode(row) + b"\n"
                hashes[project] = sha256(payload).hexdigest()
                archive.writestr(entry, payload, compress_type=ZIP_DEFLATED, compresslevel=2)
        lock.write_bytes(routes.encode(hashes))
        routes.convert(source, lock, packed, expand=False)
        routes.convert(packed, lock, restored, expand=True)
        self.assertEqual(audit.sha(source), audit.sha(restored))

    def test_float_tolerance_is_not_integer_coercion(self):
        self.assertTrue(audit.same([1.0], [1.0 + 1e-14]))
        self.assertFalse(audit.same([1.0], [1.01]))
        self.assertFalse(audit.same(1, True))

    def test_seed_pair_survives_json_but_not_reordering(self):
        record = {"bootstrap": {"seeds": (23, 24)}}
        saved = json.loads(json.dumps(record))
        self.assertTrue(audit.same(record, saved))
        saved["bootstrap"]["seeds"].reverse()
        self.assertFalse(audit.same(record, saved))

    def test_journey_requires_original_responses_in_session_order(self):
        sessions = []
        calls = []
        for phase in ("observe", "probe", "patch"):
            proof = dict(phase=phase, assignment_id=phase, receipt_sha256="answer-" + phase,
                         body_sha256="input-" + phase, requested="A", returned="A", effort="xhigh")
            (self.root / (phase + ".proof.json")).write_bytes(routes.encode([proof]))
            sessions.append(proof)
            calls.append(dict(group="journey-" + phase, assignment_id=phase,
                              response_sha256=proof["receipt_sha256"], receipt_sha256="wrapper",
                              body_sha256=proof["body_sha256"], role="primary", branch="SQL",
                              effort="xhigh", model="A"))
        score = [dict(role="primary", branch="SQL", sessions=sessions)]
        path = self.root / "score.json"
        path.write_bytes(routes.encode(score))
        audit.journey_links(self.root, reversed(calls))
        calls[1]["response_sha256"] = calls[0]["response_sha256"]
        with self.assertRaisesRegex(ValueError, "receipt"):
            audit.journey_links(self.root, calls)
        sessions.reverse()
        path.write_bytes(routes.encode(score))
        with self.assertRaisesRegex(ValueError, "session order"):
            audit.journey_links(self.root, calls)
