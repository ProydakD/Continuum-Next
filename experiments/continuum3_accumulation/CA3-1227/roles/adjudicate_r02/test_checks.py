"""Negative controls for the checker, never running historical JavaScript."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import snapshots
import verify


class AdjudicationTests(unittest.TestCase):
    def test_spacing_never_normalizes_case(self):
        compare = snapshots.accepted_difference
        self.assertTrue(compare("spacing", "Mixed ( x )", "Mixed(x)"))
        self.assertFalse(compare("spacing", "Mixed(x)", "mixed(x)"))

    def test_one_added_comma_only(self):
        compare = snapshots.accepted_difference
        self.assertTrue(compare("comma", "a\nb", "a,\nb"))
        self.assertFalse(compare("comma", "a\nb", "a,\nB"))
        self.assertFalse(compare("comma", "a\nb", "a,\nb,"))

    def test_identifier_not_body(self):
        compare = snapshots.accepted_difference
        self.assertTrue(compare("binding", "function a() {}", "function b() {}"))
        self.assertFalse(compare("binding", "function a() {}", "function b() { x }"))
        self.assertFalse(compare("binding", "function a() {}", "const b() {}"))

    def test_reversal_requires_same_content_and_changed_break(self):
        compare = snapshots.accepted_difference
        old = "  @a\n  components: B<C>;\n"
        new = "  @a components: B<\n    C\n  >;\n"
        self.assertTrue(compare("reversed", old, new))
        self.assertFalse(compare("reversed", old, new.replace("C", "D")))
        self.assertFalse(compare("reversed", old, old))

    def test_source_match_levels(self):
        sample = {"input_sha256": verify.digest(b"a\nb"), "compact_sha256": verify.digest(b"ab")}
        self.assertEqual(verify.matches(24, "a\r\nb", sample), [[1, "literal"]])
        self.assertEqual(verify.matches(24, "a\n b", sample), [[1, "compact"]])
        self.assertFalse(verify.matches(24, "A\n b", sample))

    def test_entry_checks_content_and_object(self):
        marker = chr(96)
        raw = f"exports[{marker}a{marker}] = {marker}\nin\n~~~~~~~~~~~~~~~~\nout\n\n{marker};"
        data = {(1, "test"): ("oid", raw)}
        entry = dict(blob="oid", path="test", entry_sha256=next(snapshots.entries(raw))[1])
        self.assertEqual(snapshots.checked_entry(data, 1, entry, "a")[1], "out\n")
        for field, value in (("blob", "other"), ("entry_sha256", "0"*64)):
            with self.assertRaises(ValueError):
                snapshots.checked_entry(data, 1, dict(entry, **{field: value}), "a")
        with self.assertRaises(ValueError):
            snapshots.checked_entry(data, 1, entry, "b")

    def test_modified_opening_fails(self):
        openings, events = verify.endpoints()
        item = verify.read_rows(verify.LAB / "private/corpus/r02/deduplicated.jsonl")
        point = verify.keyed(verify.PC / "task-ledger.jsonl")[25]
        review = verify.keyed(verify.PC / "review.jsonl", "id")[point["id"]]
        meta = verify.read(verify.LAB / "private/field_r02/cases" / point["id"] / "meta.json")
        args = (events, review, meta, item[point["position"]-1], review["proof"]["earliest_git"])
        verify.match_source(25, openings[25], *args)
        with self.assertRaises(ValueError):
            verify.match_source(25, dict(openings[25], body_sha256="0"*64), *args)
        with self.assertRaises(ValueError):
            verify.match_source(25, openings[25], *args[:-1], openings[25]["created"])


if __name__ == "__main__":
    unittest.main()
