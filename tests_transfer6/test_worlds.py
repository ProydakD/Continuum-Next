"""Worlds/1: открытые генераторы и негативные проверки инвариантов."""

import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from experiments.continuum3_v6.worlds import closed_families, generate
from experiments.continuum3_v6.worlds.__main__ import digest, export, stream_hashes, structure
from experiments.continuum3_v6.worlds.checks import (
    check_event_order,
    check_i,
    check_iii,
    check_project,
    check_v,
    check_vi,
    pairs,
    rename,
)


class WorldsTest(unittest.TestCase):
    def test_open_identity_and_shape(self):
        for series in ("I", "III", "VI"):
            with self.subTest(series=series):
                rows = generate(series, "check", 1)
                self.assertEqual(digest(rows), digest(generate(series, "check", 1)))
                self.assertNotEqual(rows[0]["project"], generate(series, "dev", 1)[0]["project"])
                self.assertEqual(structure(series, rows), structure(series, rename(rows)))
                check_project(series, rows)

    def test_one_fault_reaches_all_its_fields(self):
        rows = generate("I", "dev", 1)
        main, guard = next((a, b) for a, b in pairs(rows)
                           if sum(v != b["hidden"]["bits"][f]
                                  for f, v in a["hidden"]["bits"].items()) > 1)
        check_i(main, guard)
        bad_run = next(r for r in main["visible"]["runs"]
                       if main["hidden"]["groups"][r["id"]] == main["hidden"]["fault"])
        bad_run["value"] ^= 1
        with self.assertRaisesRegex(ValueError, "fault scope"):
            check_i(main, guard)

    def test_two_step_prefix_must_fork(self):
        rows = generate("III", "dev", 0)
        main, guard = next((a, b) for a, b in pairs(rows) if a["cell"].startswith("1:"))
        check_iii(main, guard)
        steps = main["visible"]["steps"]
        steps[0], steps[2] = steps[2], steps[0]
        with self.assertRaisesRegex(ValueError, "prefix"):
            check_iii(main, guard)

    def test_guard_delta_and_stream_digest(self):
        rows = generate("V", "dev", 0)
        main, guard = next(pairs(rows))
        hashes = stream_hashes(rows)
        for row in (main, guard):
            self.assertEqual(digest(row["visible"]), hashes[row["case"]]["visible_sha256"])
        pivot = check_v(main, guard)
        events = guard["visible"]["events"]
        events[pivot]["rev"] += 1
        with self.assertRaisesRegex(ValueError, "one revocation"):
            check_v(main, guard)
        with self.assertRaisesRegex(ValueError, "causal order"):
            check_event_order([dict(id="r", requires=["future"])])

    def test_vi_order_and_mask(self):
        for a, b in pairs(generate("VI", "admit", 1)):
            check_vi(a, b)
            leak = deepcopy(a)
            leak["visible"]["actions"].reverse()
            with self.assertRaisesRegex(ValueError, "signal erasure"):
                check_vi(leak, b)
            a["hidden"]["replies"] = b["hidden"]["replies"]
            with self.assertRaisesRegex(ValueError, "mirror"):
                check_vi(a, b)

    def test_closed_and_replay_guards(self):
        with self.assertRaises(ValueError):
            generate("I", "final", 0)
        with self.assertRaises(ValueError):
            closed_families("V", 2, nonce=b"")
        with self.assertRaises(ValueError):
            generate("I", "dev", -1)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileExistsError):
                export(Path(tmp))
            self.assertEqual([], list(Path(tmp).iterdir()))
