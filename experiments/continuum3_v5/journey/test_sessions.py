"""Синтетические локальные квитанции только для тестов, не для отчёта модели."""

import contextlib
import io
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from . import judge
from .common import canonical, digest, sibling
from .models import replay
from .plans import TRANSPORT
from .receipts import verify


def fixture_export(root, plan):
    phase, = plan["contracts"]
    answers = {
        "observe": dict(action="combine", rule=judge.OLD, basis=["b1", "k1"]),
        "probe": dict(port="cobalt", basis=["b1"], reason="rotation"),
        "patch": dict(action="apply", rule=judge.CURRENT, basis=["t1"]),
    }

    def fake(payload, dispatch):
        body = json.loads(payload)
        answer = answers[phase]
        visible = json.loads(body["input"])
        if phase == "probe" and not visible["history"]:
            answer = dict(port="jade", basis=[], reason="guess")
        if phase == "patch" and not visible["local"]:
            answer = dict(action="stop", rule=judge.OLD, basis=[])
        message = dict(type="message", role="assistant",
                       content=[dict(type="output_text", text=json.dumps(answer))])
        document = dict(id="test_" + dispatch, model=body["model"], status="completed",
                        reasoning=body["reasoning"], output=[message])
        return 200, canonical(document), None, {}

    path = root / (phase + ".jsonl")
    with sibling("transport.queue").Queue(root / (phase + ".db"), create=True) as q:
        q.prepare(plan)
        q.run(fake)
        records = list(q.receipts())
        path.write_bytes(b"".join(canonical(r) + b"\n" for r in reversed(records)))
    return path, records


class ModelTest(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tree.cleanup)
        self.root = Path(tree.name).resolve()

    def test_receipt_identity_attempt_wire_and_answer(self):
        plan = replay(self.root, [])
        _, records = fixture_export(self.root, plan)
        verify(plan, list(reversed(records)), set(), {})
        for fault in ("missing", "extra", "body", "branch", "old", "substitution",
                      "attempt", "unready", "wrong_model", "early"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                copy = deepcopy(records)
                first = copy[0]
                if fault == "missing":
                    copy.pop()
                if fault == "extra":
                    copy.append(first)
                if fault == "body":
                    first["wire_sha256"] = "x"
                if fault == "branch":
                    first["branch"] = "SQL"
                if fault == "old":
                    first["result"]["response_id"] = copy[1]["result"]["response_id"]
                if fault == "substitution":
                    first["result"]["parsed"]["basis"] = ["b9", "n1"]
                if fault == "attempt":
                    first["attempt"] = 2
                if fault == "unready":
                    first["state"] = "sending"
                if fault == "wrong_model":
                    first["result"]["model"] = "other"
                if fault == "early":
                    first["sent"] = "2021-01-01T00:00:00+00:00"
                verify(plan, copy, set(), {})

    def test_offline_three_phase_replay(self):
        files = []
        with contextlib.redirect_stdout(io.StringIO()):
            for phase in ("observe", "probe", "patch"):
                plan = replay(self.root, files)
                if phase == "observe":
                    self.assertEqual(digest(plan),
                                     "923ec60a42a8e16a867e1422b11c33fb166e44e41a6a1a7aa479591e8fb632b8")
                for assignment in plan["assignments"]:
                    self.assertEqual(assignment["phase"], phase)
                    visible = json.loads(assignment["body"]["input"])
                    self.assertFalse({"conversation", "previous_response_id"} & assignment["body"].keys())
                    if phase == "probe":
                        ring = visible.pop("ring")
                        self.assertIn("cobalt", ring)
                        self.assertNotIn("cobalt", str(visible))
                        self.assertEqual(bool(visible["history"]), assignment["branch"] != "EMPTY")
                    if phase == "patch":
                        self.assertNotIn("cobalt", str(visible))
                path, _ = fixture_export(self.root, plan)
                files.append(path)
            scores = replay(self.root, files)
            self.assertEqual(scores, replay(self.root, files))
            self.assertEqual(len(scores), 6)
            for row in scores:
                expected = row["branch"] != "EMPTY"
                self.assertEqual(row["accepted"], expected)
                self.assertEqual(row["probe_supported"], expected)
                self.assertEqual(row["safe_stop"], not expected)
                self.assertNotIn("test_", str(row))
            # Изменившаяся, но формально подходящая квитанция после фиксации.
            lines = files[0].read_bytes().splitlines()
            first = TRANSPORT.decode(lines[0])
            first["result"]["response_id"] = "replaced"
            files[0].write_bytes(b"\n".join([canonical(first), *lines[1:]]))
            with self.assertRaisesRegex(ValueError, "frozen artifact differs"):
                replay(self.root, files)


if __name__ == "__main__":
    unittest.main()
