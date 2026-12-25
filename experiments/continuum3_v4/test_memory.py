"""Открытые положительные и отрицательные пробы хранения Transfer4."""
import json
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from continuum_next.store import IntegrityError, Store

from .memory import Memory


class TestLifecycle(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.work = Path(root.name)

    def test_mask_and_independent_constraints(self):
        cases = [("GUARD", True, []), ("INDEX", True, ["a"]),
                 ("FULL", False, ["a"]), ("RULES", False, ["a"]),
                 ("FULL", True, ["a", "b"]), ("RULES", True, ["a", "b"])]
        for mode, inference, visible in cases:
            path = self.work / f"{mode}-{inference}"
            with self.subTest(mode=mode, inference=inference), Memory(path, mode, inference=inference) as m:
                m.put("a", 1)
                m.put("b", 2, kind="rule", dependencies=["a"])
                m.put("ban", {"area": "local"}, kind="constraint")
                m.restart()
                self.assertEqual(m.keys(), visible + ["ban"])
                self.assertEqual(m.get("a"), 1 if "a" in visible else None)
                self.assertEqual(m.get("b"), 2 if "b" in visible else None)
                for key in visible:
                    m.revoke(key)
                self.assertEqual(m.keys(), ["ban"])
                with self.assertRaises(ValueError):
                    m.revoke("ban")
                with self.assertRaises(ValueError):
                    m.put("ban", False)
                with self.assertRaises(ValueError):
                    m.release("ban", evidence_id="")
                m.release("ban", evidence_id="probe-1")
                m.put("ban", {"area": "local"}, kind="constraint")
                m.restart()
                with self.assertRaises(ValueError):
                    m.release("ban", evidence_id="probe-1")
                self.assertEqual(m.get("ban"), {"area": "local"})
                m.release("ban", evidence_id="probe-2")
                self.assertEqual(m.keys(), [])

    def test_diamond_revocation_and_reissue(self):
        digests = []
        for mode in ("RULES", "FULL"):
            with self.subTest(mode=mode), Memory(self.work / mode, mode, batch_size=4) as m:
                m.put("a", 3)
                m.put("independent", 50)
                m.put("b", 4, kind="rule", dependencies=["a"])
                m.put("c", 53, kind="rule", dependencies=["a", "independent"])
                m.put("d", 57, kind="rule", dependencies=["c", "b"])
                m.put("e", 100, kind="rule", dependencies=["independent"])
                original = m.record("c")
                with self.assertRaises(ValueError):
                    m.put("c", 0, kind="rule", dependencies=["d"])
                self.assertEqual(m.restart().record("c"), original)
                self.assertEqual(m.revoke("a", "changed"), ["a", "b", "c", "d"])
                self.assertEqual(m.revoke("a"), [])
                self.assertEqual(m.restart().keys(), ["independent", "e"])
                new_a = m.put("a", 3)
                with self.assertRaises(ValueError):
                    m.put("c", 53, kind="rule", dependencies=original["dependencies"])
                m.put("c", 53, kind="rule", dependencies=["a", "independent"])
                self.assertEqual(m.record("c")["dependencies"], {"a": new_a, "independent": 2})
                self.assertFalse(m.valid("c", original["revision"]))
                self.assertTrue(m.valid("e", 6))
                self.assertIsNone(m.get("d"))
                m.put("a", 9)
                self.assertEqual(m.keys(), ["independent", "e", "a"])
                digests.append(m.audit()["digest"])
        self.assertEqual(digests[0], digests[1])

    def test_json_and_copies(self):
        with Memory(self.work, "RULES") as m:
            data = {"notes": ["цена", None, True, 3.75]}
            metadata = {"scope": "A", "conditions": {"version": 1}}
            m.put("факт", data, metadata=metadata)
            data["notes"].clear()
            metadata["conditions"].clear()
            m.get("факт")["notes"].clear()
            m.record("факт")["metadata"].clear()
            self.assertEqual(m.get("факт"), {"notes": ["цена", None, True, 3.75]})
            self.assertEqual(m.record("факт")["metadata"]["conditions"], {"version": 1})
            for value in (float("nan"), (1,), {2: "two"}, self.work):
                with self.assertRaises(ValueError):
                    m.put("bad", value)
            for basis in ([], ["missing"], ["факт", "факт"], {"факт": True}):
                with self.assertRaises(ValueError):
                    m.put("bad", 1, kind="rule", dependencies=basis)
            self.assertEqual(m.audit()["revision"], 1)

    def test_store_cursor_and_fresh_process(self):
        with Memory(self.work) as m:
            for i in range(107):
                m.put(str(i), i * 2)
        code = """
import json, sys
from pathlib import Path
from experiments.continuum3_v4.memory import Memory
with Memory(Path(sys.argv[1]), page_size=17) as m:
    print(json.dumps([m.audit(), [m.get(k) for k in m.keys()]]))
"""
        child = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", code, str(self.work)],
                               cwd=Path(__file__).resolve().parents[2], capture_output=True, check=True)
        audit, values = json.loads(child.stdout)
        self.assertEqual(values, list(range(0, 214, 2)))
        self.assertTrue(audit["strict"])
        self.assertEqual(audit["events"], 107)
        self.assertEqual(audit["pages"], 7)
        self.assertEqual([p["after_seq"] for p in audit["page_log"]], list(range(0, 107, 17)))
        self.assertEqual([p["next_seq"] for p in audit["page_log"]], [17, 34, 51, 68, 85, 102, 107])
        self.assertEqual([p["at_seq"] for p in audit["page_log"]], [None] + [107] * 6)
        self.assertEqual({p["cursor"] for p in audit["page_log"]}, {107})
        self.assertFalse(audit["page_log"][-1]["has_more"])
        store = Store(self.work / "ledger.sqlite3", strict=True, create=False)
        self.assertEqual(store.audit(anchor=audit["anchor"])["events"], 107)

    def test_512_and_multipart_across_pages(self):
        large = [sha256(str(i).encode()).hexdigest() for i in range(120)]
        digests = []
        for mode, batch in (("RULES", 8), ("FULL", 32)):
            path = self.work / mode
            with Memory(path, mode, batch_size=batch, page_size=2) as m:
                for i in range(512):
                    m.put(str(i), {"step": i})
                m.put("large", large)
                with Memory(path, mode) as reader:
                    self.assertIsNone(reader.get("large"))
                audit = m.audit()
                if mode == "FULL":
                    self.assertGreater(audit["events"], 17)
                digests.append(audit["digest"])
            with Memory(path, mode) as restored:
                self.assertEqual(restored.get("large"), large)
                self.assertEqual(restored.get("511"), {"step": 511})
                self.assertEqual(len(restored.keys()), 513)
        self.assertEqual(digests[0], digests[1])

    def test_torn_or_changed_journal_fails_closed(self):
        with Memory(self.work, "RULES") as m:
            m.put("a", 1)
            m.put("b", 2)
        log = self.work / "journal.jsonl"
        first, second = log.read_bytes().splitlines(keepends=True)
        for bad in (first, first + first, second + first, first + second[:-1],
                    first + second.replace(b'"value":2', b'"value":9')):
            log.write_bytes(bad)
            with self.assertRaises(IntegrityError):
                Memory(self.work, "RULES")

    def test_changed_configuration_and_unexpected_store_write(self):
        with Memory(self.work) as m:
            m.put("a", 1)
            with self.assertRaises(IntegrityError):
                Memory(self.work, "GUARD")
            with self.assertRaises(IntegrityError):
                Memory(self.work, inference=False)
            store = Store(self.work / "ledger.sqlite3", strict=True, create=False)
            store.create_task("foreign", "synthetic", "outside journal")
            with self.assertRaises(IntegrityError):
                m.restart()
            with self.assertRaises(RuntimeError):
                m.get("a")

    def test_incomplete_flush_and_missing_marker(self):
        with Memory(self.work, "RULES", batch_size=4) as m:
            m.put("a", 1)
            (self.work / "journal.jsonl").unlink()
            with self.assertRaises(FileNotFoundError):
                m.flush()
            with self.assertRaises(RuntimeError):
                m.get("a")
        with self.assertRaises(IntegrityError):
            Memory(self.work, "RULES")
        with Memory(self.work / "new", "FULL") as m:
            m.put("a", 1)
        (self.work / "new" / "memory.json").unlink()
        with self.assertRaises(IntegrityError):
            Memory(self.work / "new", "RULES")

    def test_changed_applicability_and_stalled_page(self):
        with Memory(self.work) as m:
            m.put("a", 1)
        store = Store(self.work / "ledger.sqlite3", strict=True, create=False)
        page = store.project_rules()
        page["rules"][0]["usable"] = False
        with patch.object(Store, "project_rules", return_value=page):
            with self.assertRaises(IntegrityError):
                Memory(self.work)
        page = store.changes(include_cursor=True)
        page.update(events=[], next_seq=0, has_more=True)
        with patch.object(Store, "changes", return_value=page):
            with self.assertRaises(IntegrityError):
                Memory(self.work)
