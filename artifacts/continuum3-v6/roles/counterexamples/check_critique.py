"""Автономные искусственные проверки. Реальные назначения не читаются."""

import hashlib
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from critique import SERIES, break_even, check_panel, critique, losses


def encode(body):
    return json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sha(body):
    return hashlib.sha256(body).hexdigest()


def sample(series, values, controls=None):
    _, candidate, reference = SERIES[series]
    projects = [f"project{i}" for i in range(len(values))]
    rows = []
    for metric, pairs in [(series, values), (series + "_guard", controls or values)]:
        for project, (a, b) in zip(projects, pairs, strict=True):
            rows.append(dict(metric=metric, project=project, candidate=candidate,
                             reference=reference, a=a, b=b, violations=0))
    return {series: projects}, rows


class CheckCritique(unittest.TestCase):
    def test_loss_masked_by_mean(self):
        roster, rows = sample("I", [(0, 0.25), (1, 0.25), (1, 1)])
        rows[0]["violations"] = 2
        panels = check_panel("I", roster, map(encode, rows))
        main = losses("I", panels["I"])
        self.assertEqual((main["wins"], main["ties"], main["losses"]), (1, 1, 1))
        self.assertEqual(main["first_loss"]["line"], 1)
        self.assertEqual(main["violations"], 2)
        self.assertEqual(main["effect"], 1 / 6)
        self.assertEqual(main["optimistic_gain_if_all_correct"], 0.5)
        self.assertEqual(main["leave_project_out"]["min"], {"without": "project1", "effect": -0.125})

    def test_saving_cost_not_time(self):
        roster, rows = sample("III", [(1, 2), (4, 4)], [(11, 10), (6, 5)])
        panels = check_panel("III", roster, map(encode, rows))
        self.assertAlmostEqual(losses("III", panels["III"])["effect"], 1 / 6)
        self.assertAlmostEqual(break_even(panels)["break_even_main_share"], 2 / 3)
        for pair, all_tied in [((2, 1), False), ((1, 1), True)]:
            roster, rows = sample("III", [pair])
            result = break_even(check_panel("III", roster, map(encode, rows)))
            self.assertIsNone(result["break_even_main_share"])
            self.assertEqual(result["all_shares_tied"], all_tied)

    def test_geometric_saving(self):
        roster, rows = sample("II", [(8, 10), (18, 20)])
        panels = check_panel("II", roster, map(encode, rows[::-1]))
        main = losses("II", panels["II"])
        self.assertEqual(main["wins"], 2)
        self.assertAlmostEqual(main["effect"], 1 - 0.72**0.5)
        self.assertAlmostEqual(main["leave_project_out"]["min"]["effect"], 0.1)

    def test_broken_panels(self):
        roster, rows = sample("II", [(8, 10)])
        for change in ({"reference": "SQL"}, {"a": False}, {"a": 0}, {"violations": -1}):
            with self.assertRaises(ValueError):
                check_panel("II", roster, map(encode, [rows[0] | change, rows[1]]))
        for broken in (rows[1:], rows + rows[:1]):
            with self.assertRaises(ValueError):
                check_panel("II", roster, map(encode, broken))

    def test_only_pinned_public_panels(self):
        roster, rows = sample("V", [(1, 1)])
        inputs = {
            "roles/retrieval/roster.json": encode(roster),
            "roles/retrieval/rows.jsonl": b"".join(encode(r) + b"\n" for r in rows),
        }
        files = {path: sha(body) for path, body in inputs.items()}
        files["roles/other/file"] = "0" * 64
        manifest = encode({"files": files})
        inputs["snapshot.json"] = manifest
        with patch.object(Path, "read_bytes", lambda p: inputs[p.as_posix()]):
            report = critique(Path("snapshot.json"), sha(manifest))
            self.assertIsNone(report["series"]["V"]["panels"]["V"]["leave_project_out"])
            self.assertEqual(report["series"]["III"]["status"], "no_panel_export")
            self.assertNotIn("VI", report["series"])
            with self.assertRaisesRegex(ValueError, "sha256 mismatch: snapshot"):
                critique(Path("snapshot.json"), "1" * 64)
            inputs["roles/retrieval/rows.jsonl"] += b" "
            with self.assertRaisesRegex(ValueError, "sha256 mismatch: rows"):
                critique(Path("snapshot.json"), sha(manifest))


if __name__ == "__main__":
    unittest.main(verbosity=2)
