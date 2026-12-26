"""Отдельные проверки импорта и отсечения утечки в пилоте IV; без сети и Node."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.continuum3_v6.corpus.replay import (
    replay, validate_case, verify_families, verify_receipt,
)
from experiments.continuum3_v6.corpus.snapshots import (
    checked_path, export, read, snapshot,
)


ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "artifacts" / "continuum3-v6" / "roles" / "corpus"


class CorpusTest(unittest.TestCase):
    def setUp(self):
        self.rows = read(CORPUS / "public" / "index.json")["cases"]
        self.selection = read(CORPUS / "inputs" / "selection.json")

    def test_pilot_repeats_without_docker_or_overwrite(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "run"
            result = replay(CORPUS, path)
            self.assertEqual(read(path / "verification.json"), result)
            self.assertEqual((result["cases"], result["observations"], result["final"]), (4, 8, 0))
            self.assertEqual(sum(pair["same_family"] for pair in result["comparisons"]), 2)
            with self.assertRaises(FileExistsError):
                replay(CORPUS, path)

    def test_family_does_not_cross_splits(self):
        self.rows[0]["split"] = "check"
        with self.assertRaisesRegex(ValueError, "семейство"):
            verify_families(self.rows, self.selection)

    def test_shared_root_or_owner_disallowed(self):
        for field in ("owner", "roots"):
            with self.subTest(field=field):
                selection = deepcopy(self.selection)
                first, second = selection["projects"][:2]
                second[field] = first[field]
                with self.assertRaises(ValueError):
                    verify_families(self.rows, selection)

    def test_single_panel_disallowed(self):
        with self.assertRaisesRegex(ValueError, "панели"):
            verify_families(self.rows[1:], self.selection)

    def test_history_and_source_must_match(self):
        for field, value in (("at", "2030-01-01T00:00:00Z"), ("stdout", "null"),
                             ("revision", "0" * 40), ("text", "не измерено"), ("session", 2)):
            with self.subTest(field=field):
                row = deepcopy(self.rows[0])
                row["observations"][0][field] = value
                with self.assertRaises(ValueError):
                    list(validate_case(CORPUS, row, self.selection))

    def test_commit_and_permission_binding(self):
        for field, value in (("permissions", {"transfer": True}),
                             ("snapshot", "0" * 64), ("case", "../private")):
            row = dict(self.rows[0], **{field: value})
            with self.assertRaises(ValueError):
                list(validate_case(CORPUS, row, self.selection))

    def test_changed_command_fails_even_for_same_stdout(self):
        row = self.rows[0]
        record = read(CORPUS / "inputs" / "records" / "iv-01.json")["history"][0]
        log = read(CORPUS / "inputs" / "logs" / "iv-01" / "1.json")
        log["args"].remove("--network=none")
        with self.assertRaisesRegex(ValueError, "команда"):
            verify_receipt(CORPUS / "inputs" / "historical" / "iv-01" / "1",
                           row["observations"][0], record, log)

    def test_export_rejects_bad_revision_and_paths_before_git(self):
        for name in ("..", "/a", "a/.git", "a/../b", "C:/bad", "n\\file", "x//file", ".env"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                checked_path(name)
        with self.assertRaises(ValueError):
            export(ROOT, "main", ROOT, ["lib"])

    def test_loss_of_notice_or_byte_drift(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            for name in ("package.json", "index.js"):
                (base / name).write_bytes(b"{}\n")
            with self.assertRaisesRegex(ValueError, "Неполная"):
                snapshot(base)
            (base / "LICENSE").write_bytes(b"notice\n")
            previous = snapshot(base)
            (base / "index.js").write_bytes(b"{}\r\n")
            self.assertNotEqual(snapshot(base), previous)


if __name__ == "__main__":
    unittest.main()
