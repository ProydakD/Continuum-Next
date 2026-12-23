import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from continuum_next.archive import Archive
from continuum_next.mempalace_import import import_drawers


class ArchiveRoundtrip(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.archive = Archive(SimpleNamespace(home=home, workspace="test", wings=("demo",)))
        self.source = home / "input.json"
        self.target = home / "archives" / "notes.sqlite3"
        self.options = dict(wing="demo", workspace="demo", target=self.target, working_db=home / "live.db")

    def publish(self, *notes):
        self.source.write_text(json.dumps([{"wing": "demo", "id": str(i), **note}
                                           for i, note in enumerate(notes)]), encoding="utf8")
        preview = import_drawers(self.source, **self.options)
        report = import_drawers(self.source, apply=True, expected_sha256=preview["sha256"], **self.options)
        self.assertEqual(report["imported"], len(notes), report["rows"])
        self.assertFalse(self.options["working_db"].exists())
        row = dict(wing="demo", group="notes", key="notes", verified=len(notes),
                   dbsha=sha256(self.target.read_bytes()).hexdigest())
        catalog = self.target.parent / "catalog.json"
        catalog.write_text(json.dumps({"schema": 1, "projects": [row]}), encoding="utf8")
        self.archive.pins.mkdir()
        (self.archive.pins / "catalog.sha256").write_text(sha256(catalog.read_bytes()).hexdigest(), encoding="ascii")

    def test_roundtrip_repeated_text_distinct_ids(self):
        text = "поставка quartz"
        self.publish(dict(content=text, room="a"), dict(content=text, room="b"))
        before = self.target.read_bytes()
        result = self.archive.search("demo", "quartz")
        self.assertEqual({m["drawer_id"] for m in result["matches"]}, {"0", "1"})
        for hit in result["matches"]:
            by_id = self.archive.show("demo", drawer_id=hit["drawer_id"])
            self.assertEqual(by_id, self.archive.show("demo", task_id=hit["task_id"]))
            self.assertEqual((by_id["action"], by_id["usable"], by_id["text"]), ("recheck", False, text))
        self.assertEqual(self.target.read_bytes(), before)

    def test_preview_prefers_distinct_words_and_keeps_source_offset(self):
        text = "quartz " * 160 + "ß " * 630 + "walnut, quartz"
        self.publish(dict(content=text))
        for query in ("quartz walnut", "walnut quartz", "quartz, walnut"):
            hit, = self.archive.search("demo", query, mode="lexical")["matches"]
            self.assertIn("walnut, quartz", hit["preview"][:360])
            self.assertEqual(hit["preview"], text[hit["preview_offset"]:][:600])

    def test_large_origin_does_not_block_pagination(self):
        text = "📦" * 3000
        source = "📄" * 3900
        self.publish(dict(content=text, source=source))
        offset = 0
        pieces = []
        while offset is not None:
            page = self.archive.show("demo", drawer_id="0", offset=offset)
            self.assertEqual(page["origin"]["source"], source)
            self.assertTrue(page["text"])
            pieces.append(page["text"])
            if page["next_offset"] is not None:
                self.assertEqual(page["next_offset"], offset + len(page["text"]))
            offset = page["next_offset"]
        self.assertEqual("".join(pieces), text)

    def test_bad_lines_keep_numbers_and_safe_diagnostics(self):
        src = self.source.with_suffix(".jsonl")
        src.write_bytes(b'\nnull\n{"some":"PRIVATE"\n\xff\n{"wing":"demo","content":"fine","id":"a"}\n')
        report = import_drawers(src, apply=True, **self.options)
        self.assertNotIn("PRIVATE", str(report))
        self.assertEqual([(r["row"], r.get("reason"), r.get("detail")) for r in report["rows"]], [
            (2, "invalid_record", None), (3, "invalid_record", "invalid_json"),
            (4, "invalid_record", "invalid_utf8"), (5, None, None)])
        self.assertEqual(report["imported"], 1)

    def test_collection_constraints_apply_at_both_levels(self):
        variants = [{}, {"collection": "other"}, {"metadata": {"collection": "other"}},
                    {"collection": "local", "metadata": {"collection": "other"}},
                    {"metadata": {"collection": "local"}}, {"collection": None}]
        rows = [dict(id=str(i), wing="demo", content="ok", **v) for i, v in enumerate(variants)]
        self.source.write_text(json.dumps(rows), encoding="utf8")
        report = import_drawers(self.source, collection="local", apply=True, **self.options)
        self.assertEqual(report["imported"], 2)
        self.assertEqual([r["row"] for r in report["rows"] if r.get("reason") == "conflicting_collection"],
                         [2, 3, 4, 6])

    def test_group_manifest_warning_counts_groups_not_fragments(self):
        src = self.source.with_suffix(".db")
        with closing(sqlite3.connect(src)) as db:
            db.executescript("""
                CREATE TABLE collections(id, name);
                INSERT INTO collections VALUES(1, 'mempalace_drawers');
                CREATE TABLE documents(id, collection_id, document, metadata_json);
            """)
            for key, declaration in [("a", {}), ("b", {"chunks": 2}), ("c", {"chunk_ids": ["c0", "c1"]})]:
                for index in range(2):
                    meta = dict(wing="demo", parent_drawer_id=key, chunk_index=index)
                    if index == 1:
                        meta.update(declaration)
                    db.execute("INSERT INTO documents VALUES (?,1,?,?)",
                               (key + str(index), "part", json.dumps(meta)))
            db.execute("INSERT INTO documents VALUES ('solo',1,'plain',?)", (json.dumps({"wing": "demo"}),))
            db.commit()
        before = src.read_bytes()
        for apply in (False, True):
            report = import_drawers(src, apply=apply, **self.options)
            self.assertEqual(report["source"]["groups_without_manifest"], 1)
            self.assertEqual(report["total"], 4)
        self.assertEqual(src.read_bytes(), before)
