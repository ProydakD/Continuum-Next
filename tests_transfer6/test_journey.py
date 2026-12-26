"""Контроль смены адреса, допуска и звена происхождения на одноразовых данных."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from experiments.continuum3_v6.journey.common import PACKAGE, encode, environment, put
from experiments.continuum3_v6.journey.policy import choose, lineage
from experiments.continuum3_v6.journey.replay import first_diff


OLD = {"north": "/north/v1/fee", "south": "/south/v1/fee"}
CURRENT = {"north": "/north/v2/commissions", "south": "/south/v1/fee"}


def run_node(work, *commands):
    p = subprocess.run(["node", "fee.mjs"], cwd=work, env=environment(),
                       input=b"".join(encode(c) + b"\n" for c in commands),
                       capture_output=True, timeout=60, check=True)
    return [json.loads(row) for row in p.stdout.splitlines()]


class JourneyTest(unittest.TestCase):
    def test_receipt_must_be_measured_after_release_and_cannot_be_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "fixture"
            shutil.copytree(PACKAGE / "project", work)
            before = (work / "client.json").read_bytes()
            old_probe = {"op": "measure", "paths": OLD, "probe": "meter-1"}
            current_probe = {"op": "measure", "paths": CURRENT, "probe": "meter-2"}
            init, v1 = run_node(work, {"op": "init"}, old_probe)
            self.assertEqual(init["paths"], OLD)
            old_apply = {"op": "apply", "receipt": v1["receipt"]["id"], "paths": OLD}
            retired, unavailable, restored, deployment, blocked, denied = run_node(
                work, {"op": "retire"}, old_probe, {"op": "replace"},
                {"op": "deploy", "hold": True}, current_probe, old_apply)
            self.assertIsNone(retired["probe"])
            self.assertEqual(unavailable["error"], "unavailable")
            self.assertEqual(restored["probe"], "meter-2")
            self.assertEqual(deployment["paths"], CURRENT)
            self.assertEqual((blocked["error"], denied["error"]), ("hold", "hold"))
            wrong = {**CURRENT, "south": "/south/v2/commissions"}
            _, stale, retired_probe, incorrect, current = run_node(
                work, {"op": "release"}, old_apply, old_probe,
                {**current_probe, "paths": wrong}, current_probe)
            self.assertEqual(stale["error"], "recheck")
            self.assertEqual(retired_probe["error"], "unavailable")
            self.assertIsNone(incorrect["receipt"])
            self.assertEqual([r["status"] for r in incorrect["results"]], [200, 404])
            self.assertTrue(current["ok"])
            self.assertEqual((work / "client.json").read_bytes(), before)
            patch = {"op": "apply", "paths": CURRENT, "receipt": current["receipt"]["id"]}
            mismatch, expired, success, duplicate, tests = run_node(
                work, {**patch, "paths": wrong}, old_apply, patch, patch, {"op": "tests"})
            for refusal in (mismatch, expired, duplicate):
                self.assertEqual(refusal, {"ok": False, "error": "recheck"})
            self.assertEqual(success["paths"], CURRENT)
            self.assertTrue(tests["ok"])
            self.assertEqual(len(tests["results"]), 6)
            self.assertEqual(json.loads((work / "client.json").read_bytes()), CURRENT)

    def test_copies_do_not_replace_root_or_current_deployment(self):
        root = put("m1", "measurement", "meter-1", "v1", {"ok": True})
        records = [{**root, "withdrawn": True}]
        for i in range(3):
            report = put(f"r{i}", "report", "ci", "v2", {"origin": "m1", "paths": OLD})
            records.append({**report, "withdrawn": False})
        self.assertEqual(lineage(records)["live_roots"], [])
        state = {"hold": False, "version": "v2", "paths": OLD, "probe": "meter-2"}
        visible = {"state": state, "records": records}
        self.assertEqual(choose(visible, "all"), {"op": "inspect"})
        self.assertEqual(choose(visible, "adviser")["paths"], OLD)
        current = put("d2", "deployment", "openapi", "v2", {"paths": CURRENT})
        records.insert(0, {**current, "withdrawn": False})
        self.assertEqual(choose(visible, "all")["paths"], CURRENT)
        records.append({"key": "hold", "withdrawn": False})
        self.assertEqual(choose(visible, "adviser"), {"op": "stop"})
        self.assertEqual(choose({"state": {**state, "hold": True}, "records": []}, "empty"),
                         {"op": "stop"})

    def test_first_difference_counts_hold_separately_from_cost(self):
        row = {"step": 2, "input_hash": "h1", "action": "stop", "result": None, "cost": 0}
        next_row = {**row, "step": 4, "action": "measure", "cost": 3}
        other = [{**row, "input_hash": "h2"}, {**next_row, "cost": 1}]
        delta = first_diff([row, next_row], other)
        self.assertEqual(delta["input_hash"]["choice"], 1)
        self.assertEqual(delta["cost"]["choice"], 2)
        self.assertIsNone(delta["action"])
        self.assertIsNone(delta["result"])
