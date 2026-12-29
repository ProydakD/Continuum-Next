"""Контракт кэша без установки ONNX. Реальная модель: tools/benchmark_search.py --encoder-dir."""
import json
import struct
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from continuum_next import ConflictError, Store, embeddings
from continuum_next.compact import compact_context, expand_context
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project


class FixtureEncoder:
    def __init__(self, fingerprint):
        self.fingerprint = fingerprint
        self.calls = []

    def encode(self, text):
        self.calls.append(text)
        if "doctor" in text or "clinic" in text:
            axis = 0
        elif "ocean" in text or "whale" in text:
            axis = 1
        else:
            axis = 2
        values = [0.0] * 384
        values[axis] = 1.0
        return struct.pack("<384f", *values)

    @staticmethod
    def similarity(q, x):
        return float(x == q)


class LocalEncoder(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = Store(self.root / "vectors.db", actor="tester", encoder_dir=self.root)
        self.key = self.store.create_task("clinic", "urgent", "plan")["id"]
        self.other = self.store.create_task("whale", "mammal", "plan")["id"]
        self.outside = self.store.create_task("doctor", "in another project", "plan", workspace="foreign")["id"]
        self.model = FixtureEncoder("first")

    def test_title_match_retrieves_the_task_and_keeps_document_matches(self):
        # У стенда clinic в цели определяет весь документ, а whale в заголовке — другую ось.
        key = self.store.create_task("whale", "clinic", "plan")["id"]
        path = self.root / "retrieval.json"
        with patch.object(embeddings, "load", return_value=self.model):
            self.store.rebuild_index()
            baseline = self.store.context("ocean", semantic=True)
            self.assertEqual([row["task_id"] for row in baseline["matches"]], [self.other])
            path.write_text('{"title_vector":true}', encoding="utf-8")
            fresh = self.store.context("ocean", semantic=True)
            self.assertTrue(fresh["encoder"]["title_vector"])
            self.assertEqual([r["task_id"] for r in fresh["matches"]], [key, self.other])
            self.assertEqual(fresh, self.store.context("ocean", semantic=True, full_scan=True))
            for staged in (False, True):
                report = self.store.rebuild_index(staged=staged)
                self.assertEqual(report["encoder"], {"fingerprint": "first", "vectors": 3, "title_vectors": 3})
                self.model.calls.clear()
                self.assertEqual(fresh, self.store.context("ocean", semantic=True))
                self.assertEqual(self.model.calls, ["ocean"])
                document = self.store.context("doctor", semantic=True)
                self.assertEqual([r["task_id"] for r in document["matches"]], [key, self.key])

            first = self.store.context("ocean", semantic=True, limit=1, page="first")
            page = first["next_page"]
            second = self.store.context("ocean", semantic=True, page=page)
            self.assertEqual(first["matches"] + second["matches"], fresh["matches"])
            path.unlink()
            self.assertEqual(baseline, self.store.context("ocean", semantic=True))
            with self.assertRaisesRegex(ValueError, "restart"):
                self.store.context("ocean", semantic=True, page=page)

    def test_title_policy_validation_and_staged_change(self):
        path = self.root / "retrieval.json"
        with patch.object(embeddings, "load", return_value=self.model):
            for spec in ({"title_vector": 1}, {"title_vector": True, "min_cosine": 0.4},
                         {"title_vector": True, "unknown": 1}, {}):
                path.write_text(json.dumps(spec), encoding="utf-8")
                with self.assertRaises(embeddings.EncoderError):
                    self.store.context("doctor", semantic=True)
            policy = dict(title_vector=True, fingerprint="first", min_cosine=0.3)
            path.write_text(json.dumps(policy), encoding="utf-8")
            self.assertEqual(self.store.context("doctor", semantic=True)["encoder"]["min_cosine"], 0.3)
            encode = self.model.encode

            def switch_mode(text):
                path.write_text('{"title_vector":false}', encoding="utf-8")
                return encode(text)

            with (patch.object(self.model, "encode", side_effect=switch_mode),
                  self.assertRaisesRegex(ConflictError, "encoder")):
                self.store.rebuild_index(staged=True)
            with self.store._tx() as conn:
                self.assertFalse(embeddings._has_cache(conn))

    def test_upgrade_builds_requested_vectors_only_on_the_copy(self):
        target = self.root / "upgraded.db"
        before = self.store.audit()
        with self.assertRaisesRegex(ValueError, "model.onnx"):
            self.store.upgrade_copy(target)
        self.assertFalse(target.exists())
        with patch.object(embeddings, "load", return_value=self.model):
            result = self.store.upgrade_copy(target)
            sizes = {r["workspace"]: r["encoder"]["vectors"] for r in result["indexes"]}
            self.assertEqual(sizes, {"foreign": 1, "lab": 2})
            upgraded = Store(target, encoder_dir=self.root, create=False)
            self.model.calls.clear()
            first = upgraded.context("doctor", semantic=True)
            self.assertEqual(self.model.calls, ["doctor"])
            self.assertEqual(first, upgraded.context("doctor", semantic=True, full_scan=True))
        self.assertEqual(upgraded.audit(), before)
        self.assertEqual(self.store.audit(), before)

    def test_staged_vectors_match_and_allow_writes_during_encoding(self):
        def vectors():
            with self.store._tx() as conn:
                return list(map(tuple, conn.execute("SELECT * FROM search_vectors ORDER BY task_id")))

        peer = Store(self.store.path, actor="another")
        encode = self.model.encode

        def write_during_inference(text):
            peer.create_task("During", "Encode", "Check", workspace="foreign", request_key="one")
            return encode(text)

        with patch.object(embeddings, "load", return_value=self.model):
            self.store.rebuild_index("foreign")
            report = self.store.rebuild_index()
            old = vectors()
            with patch.object(self.model, "encode", side_effect=write_during_inference):
                self.assertEqual(self.store.rebuild_index(staged=True), report)
            self.assertEqual(vectors(), old)
            self.assertEqual(peer.audit("foreign")["events"], 2)
            self.model.calls.clear()
            result = self.store.context("ocean", semantic=True)
            self.assertEqual(self.model.calls, ["ocean"])
            self.assertEqual(result, self.store.context("ocean", semantic=True, full_scan=True))
            with (patch.object(self.model, "encode", side_effect=ValueError("inference failed")),
                  self.assertRaisesRegex(ValueError, "inference failed")):
                self.store.rebuild_index(staged=True)
            self.assertEqual(vectors(), old)
            peer.rebuild_index(staged=True)
            self.assertEqual([r[1] for r in vectors()], [self.outside])

    def test_staged_index_does_not_replace_a_newer_vector_profile(self):
        old = FixtureEncoder("old")
        peer = Store(self.store.path, encoder_dir=self.root, actor="another")
        for encoder_dir, version in ((self.root, "second"), (None, "third")):
            store = Store(self.store.path, encoder_dir=encoder_dir)
            read = store._packet
            newer = FixtureEncoder(version)

            def interleave(*args):
                if not newer.calls:
                    with patch.object(embeddings, "load", return_value=newer):
                        peer.rebuild_index()
                return read(*args)

            with (patch.object(embeddings, "load", return_value=old),
                  patch.object(store, "_packet", side_effect=interleave),
                  self.assertRaises(ConflictError)):
                store.rebuild_index(staged=True)
            with self.store._tx() as conn:
                rows = conn.execute("SELECT model FROM search_vectors WHERE workspace='lab'").fetchall()
                self.assertEqual([r[0] for r in rows], [version, version])

    def test_staged_index_rejects_a_model_change_before_publishing(self):
        with patch.object(embeddings, "load", side_effect=[self.model, FixtureEncoder("new")]):
            with self.assertRaisesRegex(ConflictError, "encoder"):
                self.store.rebuild_index(staged=True)
        with self.store._tx() as conn:
            self.assertFalse(embeddings._has_cache(conn))

    def test_explicit_opt_in_and_clear_errors_when_model_or_dependencies_are_missing(self):
        self.assertNotIn("encoder", self.store.context("clinic"))
        with self.assertRaisesRegex(ValueError, "model.onnx"):
            self.store.context("doctor", semantic=True)
        self.assertEqual(self.store.context("doctor")["matches"], [])
        for name in ("model.onnx", "tokenizer.json"):
            (self.root / name).write_bytes(b"fixture")
        with patch.dict(sys.modules, {"numpy": None}), self.assertRaisesRegex(ValueError, "semantic extra"):
            self.store.rebuild_index()
        self.assertEqual(self.store.context("clinic")["matches"][0]["task_id"], self.key)

    def test_no_stale_vector_after_change_rebuild_and_workspace_isolation(self):
        with patch.object(embeddings, "load", return_value=self.model):
            anchor = self.store.audit()
            first = self.store.context("doctor", semantic=True)
            self.assertEqual([c["task_id"] for c in first["matches"]], [self.key])
            self.assertEqual(first["matches"][0]["similarity"], 1.0)
            self.assertEqual(self.store.rebuild_index()["encoder"], {"fingerprint": "first", "vectors": 2})
            self.assertEqual(self.store.audit(), anchor)
            self.model.calls.clear()
            self.assertEqual(self.store.context("doctor", semantic=True), first)
            self.assertEqual(self.model.calls, ["doctor"])
            self.assertEqual(self.store.context("doctor", semantic=True, full_scan=True), first)
            self.assertEqual(len(self.model.calls), 4)
            self.store.claim_task(self.other, expected_revision=1)
            self.store.checkpoint_task(self.other, "inspect", "clinic", expected_revision=2)
            self.model.calls.clear()
            changed = self.store.context("doctor", semantic=True)
            self.assertEqual(len(self.model.calls), 2)
            self.assertEqual([c["task_id"] for c in changed["matches"]], [self.other, self.key])
            self.assertEqual(changed, self.store.context("doctor", semantic=True, full_scan=True))
            self.store.rebuild_index()
            self.assertEqual(self.store.context("doctor", semantic=True), changed)

    def test_recall_after_late_encoder_failure_keeps_the_fallback_order(self):
        project = resolve_project(self.root, self.root / "profile")
        plain = ProjectStore(project)
        for i in range(3):
            plain.remember(f"Счётчик {i}", "Размер")
        opts = dict(query="Счётчик", require_match=True)
        expected = plain.recall(**opts)["current"]["matches"]
        reader = ProjectStore(project, encoder_dir=self.root)
        with patch.object(embeddings, "load", return_value=self.model):
            with patch.object(embeddings, "_MAX_UNCACHED", 1):
                first = reader.recall(**opts, limit=1, page="first")
            self.assertIn("reindex", first["encoder_warning"])
            with patch.object(embeddings, "load", side_effect=AssertionError("unexpected encoder retry")):
                second = reader.recall(**opts, page=first["current"]["next_page"], limit=1)
                last = reader.recall(**opts, page=second["current"]["next_page"])
            pages = (first, second, last)
            self.assertTrue(all(p["encoder_warning"] and "encoder" not in p["current"] for p in pages))
            self.assertEqual([c for p in pages for c in p["current"]["matches"]], expected)
            self.assertIsNone(last["current"]["next_page"])
            live = reader.recall(**opts, limit=1, page="first")["current"]
            self.assertEqual(live["encoder"]["min_cosine"], 0.9)
            self.assertNotIn("encoder_warning", reader.recall(**opts, page=live["next_page"]))
            with self.assertRaisesRegex(ValueError, "restart"):
                reader.recall(**opts, page=first["current"]["next_page"], strict=True)
        with self.assertRaisesRegex(ValueError, "restart"):
            reader.recall(**opts, page=live["next_page"])

    def test_vector_only_match_is_a_valid_page_boundary(self):
        other = self.store.create_task("clinic", "urgent", "plan")["id"]
        with patch.object(embeddings, "load", return_value=self.model):
            self.store.rebuild_index()
            first = self.store.context("doctor", semantic=True, limit=1, page="first")
            self.assertEqual(first["matches"][0]["task_id"], other)
            second = self.store.context("doctor", semantic=True, page=first["next_page"])
            self.assertEqual([c["task_id"] for c in second["matches"]], [self.key])
            self.assertEqual(second, self.store.context("doctor", semantic=True, page=first["next_page"],
                                                        full_scan=True))
            self.assertIsNone(second["next_page"])
        with patch.object(embeddings, "load", return_value=FixtureEncoder("changed")):
            with self.assertRaisesRegex(ValueError, "restart"):
                self.store.context("doctor", semantic=True, page=first["next_page"])

    def test_ignore_wrong_fingerprint_corrupt_blob_and_atomic_rollback(self):
        with patch.object(embeddings, "load", return_value=self.model):
            self.store.rebuild_index()
            reference = self.store.context("doctor", semantic=True)
            with patch.object(self.model, "encode", side_effect=ValueError("inference failed")):
                with self.assertRaisesRegex(ValueError, "inference failed"):
                    self.store.rebuild_index()
            self.model.calls.clear()
            self.assertEqual(self.store.context("doctor", semantic=True), reference)
            self.assertEqual(self.model.calls, ["doctor"])
            with self.store._tx(write=True) as conn:
                conn.execute("UPDATE search_vectors SET vector=zeroblob(1536) WHERE task_id=?", (self.key,))
            self.model.calls.clear()
            self.assertEqual(self.store.context("doctor", semantic=True), reference)
            self.assertEqual(len(self.model.calls), 2)
        new = FixtureEncoder("different")
        with patch.object(embeddings, "load", return_value=new):
            changed = self.store.context("doctor", semantic=True)
            self.assertEqual(changed["encoder"]["fingerprint"], "different")
            self.assertEqual(changed["matches"], reference["matches"])
            self.assertEqual(len(new.calls), 3)

    def test_excessive_uncached_work_requires_reindex_or_explicit_replay(self):
        with patch.object(embeddings, "load", return_value=self.model), patch.object(embeddings, "_MAX_UNCACHED", 1):
            with self.assertRaisesRegex(ValueError, "reindex"):
                self.store.context("ocean", semantic=True)
            replay = self.store.context("ocean", semantic=True, full_scan=True)
            self.store.rebuild_index()
            self.assertEqual(self.store.context("ocean", semantic=True), replay)
            self.assertEqual(replay["matches"][0]["task_id"], self.other)
            # Явная перестройка без модели удаляет кэш только выбранного пространства.
            self.store.rebuild_index("foreign")
            Store(self.store.path).rebuild_index()
            with self.store._tx() as conn:
                remaining = [row[0] for row in conn.execute("SELECT task_id FROM search_vectors")]
                self.assertEqual(remaining, [self.outside])

    def test_identifier_beats_highest_vector_similarity(self):
        self.store.claim_task(self.other, expected_revision=1)
        self.store.finish_task(self.other, "done", expected_revision=2, entries=[
            {"kind": "claim", "id": "doctor", "text": "whale"},
        ])
        with patch.object(embeddings, "load", return_value=self.model):
            self.store.rebuild_index()
            got = self.store.context("doctor", semantic=True)
            self.assertEqual([c["task_id"] for c in got["matches"]], [self.other, self.key])
            self.assertEqual(got["matches"][0]["claims"][0]["state"], "proposed")
            self.assertNotIn("similarity", got["matches"][0])
            self.assertEqual(got["matches"][1]["similarity"], 1.0)

    def test_cached_model_hit_honors_pending_file_check_without_modifying_journal(self):
        source = self.root / "fees.txt"
        source.write_bytes(b"70")
        manifest = self.root / "watch.json"
        manifest.write_text(json.dumps({"workspace": "lab", "sources": [
            dict(kind="file", path=source.name, source="fees", conditions="local"),
        ]}), encoding="utf-8")
        store = Store(self.store.path, actor="tester", encoder_dir=self.root, watch=manifest)
        store.claim_task(self.key, expected_revision=1)
        store.finish_task(self.key, "done", expected_revision=2, entries=[
            dict(kind="claim", id="policy", text="Current rate"),
            dict(kind="evidence", id="proof", text="Price list", claim="policy", stance="supports",
                 source="fees", conditions="local", sha256=sha256(source.read_bytes()).hexdigest()),
        ])
        with patch.object(embeddings, "load", return_value=self.model):
            store.rebuild_index()
            options = dict(query="doctor", semantic=True, conditions="local")
            anchor = store.audit()
            self.assertTrue(store.context(**options)["matches"][0]["claims"][0]["usable"])
            source.write_bytes(b"80")
            self.model.calls.clear()
            pending = store.context(**options)
            self.assertEqual(self.model.calls, ["doctor"])
            self.assertTrue(pending["watch"]["pending"])
            claim = pending["matches"][0]["claims"][0]
            self.assertEqual(claim["state"], "stale")
            self.assertFalse(claim["usable"])
            self.assertEqual(pending, store.context(**options, full_scan=True))
            self.assertEqual(pending, expand_context(compact_context(pending)))
            self.assertEqual(anchor, store.audit())

    def test_strong_similarity_cannot_approve_a_changed_or_retired_rule(self):
        opts = dict(kind="constraint", scope="demo", source="memo", version="a", conditions="dev",
                    reason="Order of service", expected_revision=0)
        rule = self.store.publish_rule("priority", "clinic", **opts)
        change = dict(source="memo", version="b", conditions="dev", reason="New schedule")
        report = self.store.impact(**change)
        self.store.impact(**change, confirm=report["digest"])
        with patch.object(embeddings, "load", return_value=self.model):
            self.store.rebuild_index()
            result = self.store.context("doctor", semantic=True)
            card = next(row for row in result["matches"] if row["task_id"] == rule["id"])
            self.assertEqual(card["similarity"], 1.0)
            self.assertEqual(card["rule"]["state"], "stale")
            self.assertFalse(card["rule"]["usable"])
            self.assertEqual(result, self.store.context("doctor", semantic=True, full_scan=True))
            self.store.retire_rule("priority", "No longer in force", expected_revision=2)
            self.assertEqual(self.store.rebuild_index()["encoder"]["vectors"], 2)
            active = self.store.context("doctor", semantic=True)
            self.assertEqual([row["task_id"] for row in active["matches"]], [self.key])
            self.assertEqual(active, self.store.context("doctor", semantic=True, full_scan=True))
