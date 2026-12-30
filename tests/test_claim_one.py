"""Выбор из просмотренных задач, конкурентные запросы и повтор после потери ответа."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from continuum_next import ConflictError, Store


def candidate(task_id, revision=1):
    return {"task_id": task_id, "expected_revision": revision}


class ClaimOne(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.db = Path(work.name) / "queue.sqlite3"
        self.store = Store(self.db, actor="worker")

    def create(self, title, **kwargs):
        return self.store.create_task(title, "Review", "Read", **kwargs)["id"]

    def test_race_over_shared_snapshot_and_retries(self):
        for i in range(8):
            self.create(str(i))
        page = self.store.bootstrap(lease="available")
        observed = [candidate(task["id"], task["revision"]) for task in page["tasks"]]
        workers = [Store(self.db, actor=f"agent-{i}") for i in range(8)]
        gate = Barrier(len(workers))

        def claim(worker):
            gate.wait(timeout=10)
            return worker.claim_one(observed, worker.actor)

        with ThreadPoolExecutor(len(workers)) as pool:
            results = list(pool.map(claim, workers))
        self.assertEqual({task["id"] for task in results}, {item["task_id"] for item in observed})
        for worker, task in zip(workers, results):
            self.assertEqual(worker.actor, task["lease_owner"])
            self.assertEqual(worker.claim_one(observed, worker.actor), task)
        events = self.store.changes(after_seq=page["cursor"])["events"]
        self.assertEqual([event["action"] for event in events], ["claimed"] * 8)
        self.assertEqual(self.store.audit()["events"], 16)

    def test_retry_cannot_claim_another_task(self):
        a = self.create("A", request_key="claim-one:pick")
        b = self.create("B")
        observed = [candidate(a), candidate(b)]
        first = self.store.claim_one(observed, "pick")
        self.assertEqual(first["id"], a)
        self.assertEqual(self.create("A", request_key="claim-one:pick"), a)
        self.assertEqual(self.store.claim_one(observed, "pick"), first)
        with self.assertRaises(ConflictError):
            self.store.claim_one(observed[::-1], "pick")
        with self.assertRaises(ConflictError):
            self.store.claim_one(observed, "pick", lease_seconds=300)
        with self.assertRaises(ConflictError):
            Store(self.db, actor="other").claim_one(observed, "pick")
        self.store.checkpoint_task(a, "Continue", "OK", expected_revision=2)
        with self.assertRaises(ConflictError):
            self.store.claim_one(observed, "pick")
        self.assertEqual(self.store.claim_one(observed, "new")["id"], b)
        self.assertEqual(self.store.audit()["events"], 5)

    def test_expiry_and_exhaustion(self):
        a, b = self.create("A"), self.create("B")
        other = Store(self.db, actor="other")
        with patch("continuum_next.store.time.time", return_value=100):
            self.store.claim_one([candidate(a)], "pick", lease_seconds=30)
            other.claim_task(b, expected_revision=1)
            observed = [candidate(b, 2), candidate(a, 2)]
            self.assertIsNone(self.store.claim_one(observed, "empty"))
            self.assertEqual(self.store.audit()["events"], 4)
        with patch("continuum_next.store.time.time", return_value=130):
            with self.assertRaises(ConflictError):
                self.store.claim_one([candidate(a)], "pick", lease_seconds=30)
            self.assertEqual(other.claim_one(observed, "empty")["id"], a)
            other.finish_task(a, "done", expected_revision=3)
            self.assertIsNone(self.store.claim_one([candidate(a, 4)], "done"))
            self.assertEqual(self.store.audit()["events"], 6)

    def test_validate_entire_input_before_claiming_and_respect_workspace(self):
        a = candidate(self.create("A"))
        for items in ([], [a, a], [a, dict(a, expected_revision=True)], [a, {}],
                      [a, dict(a, task_id="invalid")], [a, dict(a, extra="x")],
                      [candidate(f"{i:032x}") for i in range(13)]):
            with self.subTest(items=items), self.assertRaises(ValueError):
                self.store.claim_one(items, "pick")
        with self.assertRaises(ValueError):
            self.store.claim_one([a], " ")
        with self.assertRaises(ValueError):
            self.store.claim_one([a], "pick", lease_seconds=29)
        self.assertIsNone(self.store.claim_one([a], "pick", workspace="elsewhere"))
        self.assertEqual(self.store.audit()["events"], 1)

    def test_cli_auto(self):
        profile = self.db.parent / "profile"
        cli = [sys.executable, "-B", "-m", "continuum_next", "--auto", "--home", str(profile), "--json"]

        def run(*args, status=0):
            result = subprocess.run([*cli, *args], capture_output=True, encoding="utf-8", timeout=20)
            self.assertEqual(result.returncode, status, result.stderr)
            return result.stderr if status else json.loads(result.stdout)

        ids = [run("new", name, "--objective", "Review", "--next", "Read")["id"] for name in "AB"]
        pairs = [f"{ids[0]}=2", f"{ids[1]}=1"]
        self.assertIn("--actor", run("claim-one", *pairs, "--key", "x", status=2))
        cli.extend(["--actor", "agent"])
        run("claim-one", *pairs, "broken", "--key", "x", status=2)
        result = run("claim-one", *pairs, "--key", "x")
        self.assertEqual(result["task"]["id"], ids[1])
        self.assertEqual(run("claim-one", *pairs, "--key", "x"), result)
        self.assertIsNone(run("claim-one", *pairs, "--key", "y")["task"])
        run("claim-one", *reversed(pairs), "--key", "x", status=3)
