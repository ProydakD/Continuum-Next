"""Контроли проверяющего сценария. Ветки и документы используем только для чтения."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import check_series as audit


class SeriesControls(unittest.TestCase):
    def test_missing_and_wrong_tips(self):
        refs = audit.branches()
        with self.assertRaisesRegex(ValueError, "missing branch"):
            audit.commits({"next100/002": refs["next100/002"]}, 2)
        refs["next100/001"] = refs["next100/002"]
        with self.assertRaisesRegex(ValueError, "unexpected parent"):
            audit.commits(refs, 2)

    def test_damaged_journal(self):
        parents, _ = audit.commits(audit.branches(), 2)
        lines = (audit.SERIES / "README.md").read_text(encoding="utf-8").splitlines()
        rows = [s for s in lines if s.startswith("| [")][:2]
        with tempfile.TemporaryDirectory() as work, patch.object(audit, "ROOT", Path(work).resolve()):
            folder = audit.ROOT
            for number in ("001", "002"):
                (folder / number).mkdir()
                (folder / number / "README.md").write_bytes((audit.SERIES / number / "README.md").read_bytes())
            index = folder / "README.md"
            note = folder / "001/README.md"
            original = note.read_text(encoding="utf-8")
            index.write_bytes(((rows[0] + "\n") * 2).encode())
            with self.assertRaisesRegex(ValueError, "index order"):
                audit.validate(parents, folder)
            index.write_bytes(("\n".join(rows) + "\n").encode())
            self.assertEqual(sum(audit.validate(parents, folder).values()), 2)
            for reason, changed in [
                ("base", original.replace(parents[0][:12], "0" * 12)),
                ("broken link", original + "[probe](no-such-file.md)\n"),
                ("alternatives", original.replace("\n- ", "\n", 1)),
                ("verification", original.replace("→ код ", "? ")),
                ("format", original.replace("\n", "\r\n")),
            ]:
                with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                    note.write_bytes(changed.encode())
                    audit.validate(parents, folder)


if __name__ == "__main__":
    unittest.main()
