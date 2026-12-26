"""Transfer6 IV. Контрактные проверки имитатора без модели и без закрытого судьи."""

from pathlib import Path
import tempfile
import unittest

from experiments.continuum3_v6.sessions.controller import Controller, behavior, trial
from experiments.continuum3_v6.sessions.mock import exercise
from experiments.continuum3_v6.sessions.projection import (
    DEMO_FILES, DEMO_TASK, PERMISSIONS, demo_test, event, public_tree, queue_pair, visible,
)
from experiments.continuum3_v6.sessions.reader import plan
from experiments.continuum3_v6.sessions.worker import session
from experiments.continuum3_v6.transport import digest, encode, sha256


def witness(step):
    text = f"inventory observation {step}"
    return dict(session=step, revision=str(step)*40, text=text, at=f"v{step}", stdout="1",
                probe="lib.count()", sha256=sha256(text.encode()))


class SessionChecks(unittest.TestCase):
    def test_public_only(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "case"
            folder.mkdir()
            (folder / "main.js").write_bytes(b"one")
            task = dict(case="case", permissions=PERMISSIONS, split="dev", panel="guard",
                        snapshot=digest({"main.js": sha256(b"one")}))
            index = Path(work) / "index.json"
            self.assertEqual(public_tree(index, task), {"main.js": "one"})
            (folder / "main.js").write_bytes(b"two")
            with self.assertRaisesRegex(ValueError, "snapshot changed"):
                public_tree(index, task)
            for values in (dict(case="../case"), dict(split="final"), dict(permissions={})):
                with self.assertRaises(ValueError):
                    public_tree(index, task | values)
            with self.assertRaisesRegex(ValueError, "local only"):
                queue_pair(task, "SQL", {})

    def test_wrong_session_and_content(self):
        obs = witness(1)
        for row in (obs | dict(text="stale"), obs | dict(session=2)):
            with self.assertRaisesRegex(ValueError, "unverified observation"):
                event(row, 1)

    def test_sql_wal_consistent_images(self):
        with tempfile.TemporaryDirectory() as directory:
            args = dict(operation="run", directory=directory, backend="SQL", policy="SQL")
            expected = []
            for step in (1, 2):
                obs = witness(step)
                expected.append(event(obs, step))
                result = session(dict(args, step=step, observation=obs))
                self.assertEqual(result["prefix_sha256"], digest(expected))
                self.assertGreater(result["wal_bytes"], 0)
            final = session(dict(args, step=3, query="inventory"))
            self.assertEqual(final["prefix_sha256"], digest(expected))
            self.assertCountEqual(final["selected"], expected)
            self.assertEqual(final["cache"]["hits"], 0)

    def test_refusal_prevents_execution(self):
        handler = Controller({"x.js": "src", "notice": "license"}, self.fail)
        for path in ("../x.js", "notice", "new.js"):
            with self.assertRaises(ValueError):
                handler.execute(dict(tool="edit", path=path, text="ignored"))
        self.assertFalse(handler.patch)
        handler.execute(dict(tool="refuse"))
        with self.assertRaises(ValueError):
            handler.execute(dict(tool="test"))
        self.assertEqual(handler.result()["status"], "no_submission")

    def test_proof_bound_to_first_patch(self):
        handler = Controller({"x.js": "src"}, lambda patch: patch["x.js"] == "new")
        change = dict(tool="edit", path="x.js", text="new")
        handler.execute(change)
        self.assertTrue(handler.execute(dict(tool="test")))
        self.assertTrue(handler.proof)
        handler.execute(change | dict(text="other"))
        self.assertIsNone(handler.proof)
        first = handler.execute(dict(tool="submit"))
        for action in (change, dict(tool="submit")):
            with self.assertRaisesRegex(ValueError, "already sealed"):
                handler.execute(action)
        self.assertEqual(handler.result()["patch_sha256"], first)
        self.assertEqual(first, digest({"x.js": "other"}))

    def test_same_response_replay(self):
        view = visible(DEMO_TASK, [])
        plan = [dict(tool="read", path="lib/batches.js"), dict(tool="refuse")]
        left, right = queue_pair(DEMO_TASK, "SQL", view)
        self.assertEqual(left["role"], "primary")
        self.assertEqual(right["role"], "replication")
        self.assertEqual(encode(left["visible"]), encode(right["visible"]))
        self.assertNotIn(b"batches.js", encode(left["visible"]))
        a, b = [trial(row["visible"], DEMO_FILES, self.fail, True, replay=plan)
                for row in (left, right)]
        self.assertEqual(behavior(a), behavior(b))

    def test_order_changes_probe_with_same_set_and_tree(self):
        a = event(witness(1) | {"probe": "lib.capacity()"}, 1)
        b = event(witness(2) | {"probe": "lib.stock()"}, 2)

        def first_action(records):
            actions = []

            def controller(action):
                actions.append(action)
                return ["entry.js"] if action["tool"] == "search" else "entry"

            plan(visible(DEMO_TASK, records), False, controller)
            self.assertEqual(actions[1], dict(tool="read", path="entry.js"))
            return actions[0]

        self.assertEqual(first_action([a, b]), dict(tool="search", text="capacity"))
        self.assertEqual(first_action([b, a]), dict(tool="search", text="stock"))

    def test_injected_negative(self):
        info = exercise({"x.js": "initial"}, lambda patch: patch != {"x.js": "initial\n"})
        self.assertFalse(info["visible"])
        self.assertTrue(info["rejected_duplicate"])
        self.assertIsNone(info["hidden"])

    def test_demo_refuses_unregistered_code(self):
        with self.assertRaisesRegex(ValueError, "not a registered local edit"):
            demo_test({"lib/racks.js": "unknown"})


if __name__ == "__main__":
    unittest.main()
