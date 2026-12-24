"""Проверка результата на Store, а не прогноза программного судьи."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import ConflictError, Store
from continuum_next.ledger import canonical
from examples.planning_session import TARGET, SENSORS, independent_reader, journal, measure, prepare, record
from test_cn_delivery import snapshot


class DirectDelivery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "station"
        self.key, self.old, self.policy = prepare(self.root)
        self.db = journal(self.root)
        self.options = dict(**TARGET, direct_confirmation=True, objective="note_rank", policy=self.policy)

    def plan(self, **kw):
        return self.db.recommend(self.key, **(self.options | kw))

    def reject(self, revision, **kw):
        before = snapshot(self.db.path)
        with self.assertRaises(ConflictError):
            self.db.finish_task(self.key, "Готово", conclusions=["west"], expected_revision=revision, **(TARGET | kw))
        self.assertEqual(snapshot(self.db.path), before, "отказ оставил запись или изменил индекс")

    def exclude_two(self):
        return record(self.db, self.key, 3, measure(self.root, "north") + measure(self.root, "south"))

    def technician(self, revision):
        released = self.db.checkpoint_task(self.key, "Проверить west", "Нужен замер",
                                           expected_revision=revision)
        measured = independent_reader(self.root, self.key, released["revision"])
        self.db = journal(self.root, "technician")
        return measured

    def test_from_two_real_negatives_to_verified_delivery_only_after_fresh_measurement(self):
        revision = self.exclude_two()
        before = snapshot(self.db.path)
        self.assertIsNone(self.db.recommend(self.key, **TARGET)["recommended"])
        self.assertIsNone(self.plan(direct_confirmation=False)["recommended"])
        for objective in ("score", "note_rank", "one_probe"):
            advice = self.plan(objective=objective, compare_history=True, max_seconds=2, max_risk=1, max_cost=3)
            self.assertEqual(advice["reason"], "direct_observation_required")
            self.assertEqual((advice["target"], advice["recommended"], advice["required_outcome"]),
                             ("west", "test.west", "on"))
            self.assertEqual(advice["remaining_hypotheses"], ["west"])
            self.assertFalse(advice["verified"])
            self.assertNotEqual(advice["hypothesis_states"]["west"], "supported")
        self.assertFalse(self.db.select(self.key, ["west"], **TARGET)["included"])
        self.assertNotIn("completion", self.db.get_task(self.key))
        self.assertEqual(snapshot(self.db.path), before)
        self.reject(revision)
        actual = self.technician(revision)
        self.assertEqual(actual, {"revision": 7, "outcome": "on"})
        report = self.plan()
        self.assertEqual(report["reason"], "already_confirmed")
        self.assertIsNone(report["recommended"])
        self.assertFalse(report["verified"])
        self.assertEqual(report["confirmed_by"],
                         {"attempt": "trial.west", "evidence_id": "sample.west", "experiment": "test.west"})
        self.assertNotIn("completion", self.db.get_task(self.key))
        revision = actual["revision"]
        self.reject(revision - 1)
        self.reject(revision, version="v2")
        self.reject(revision, conditions="another")
        with patch("continuum_next.store.time.time", return_value=self.db.get_task(self.key)["lease_until"]):
            self.reject(revision)
        before = snapshot(self.db.path)
        with self.assertRaisesRegex(ConflictError, "lease"):
            journal(self.root, "other").finish_task(self.key, "Ответ", expected_revision=revision,
                                                    conclusions=["west"], **TARGET)
        self.assertEqual(snapshot(self.db.path), before)
        done = self.db.finish_task(self.key, "Сигнал есть", expected_revision=revision, conclusions=["west"], **TARGET)
        self.assertEqual(done["completion"], "verified")
        self.assertEqual(done["revision"], 8)
        self.assertEqual(self.db.audit()["events"], 11)

    def test_watch_drift_after_read_and_inside_delivery_does_not_commit(self):
        rev = self.technician(self.exclude_two())["revision"]
        report = self.plan()
        path = self.root / "west"
        path.write_bytes(b"0")
        with self.assertRaisesRegex(ValueError, "snapshot"):
            self.plan(snapshot=report["snapshot"])
        changed = self.plan()
        self.assertIsNone(changed["recommended"])
        self.assertNotEqual(changed["reason"], "already_confirmed")
        self.reject(rev)
        path.write_bytes(b"1")
        append = self.db._append

        def race(*args, **kwargs):
            result = append(*args, **kwargs)
            path.write_bytes(b"0")
            return result

        with patch.object(self.db, "_append", side_effect=race):
            self.reject(rev)
        self.assertNotIn("completion", self.db.get_task(self.key))
        self.assertEqual(path.read_bytes(), b"0")
        self.assertEqual(self.db.audit()["events"], 10)

    def test_actual_negative_is_not_technical_failure_and_does_not_close(self):
        rev = self.exclude_two()
        (self.root / "west").write_bytes(b"0")
        measured = self.technician(rev)
        self.assertEqual(measured["outcome"], "off")
        answer = self.plan()
        self.assertIsNone(answer["recommended"])
        self.assertEqual(answer["remaining_hypotheses"], [])
        # Отрицательный исход оспорил обязательный вывод: сначала пересмотр основания.
        self.assertEqual(answer["reason"], "review_sources")
        self.assertIn("no_remaining_hypotheses", {w["reason"] for w in answer["warnings"]})
        self.assertEqual({o["vote"] for o in answer["observations"] if o["used"]}, {"miss"})
        self.reject(measured["revision"])

    def test_timeout_retry_preserves_limits_and_the_explicit_link(self):
        rev = self.exclude_two()
        with self.assertRaises(subprocess.TimeoutExpired):
            subprocess.run([sys.executable, "-I", "-B", "-c", "import time; time.sleep(2)"], timeout=0.01)
        failed = dict(kind="attempt", id="deadline", experiment="test.west", text="Снять показания",
                      hypotheses=list(SENSORS), seconds=1, cost=0, source="timer", status="failed",
                      result="timeout", retry_when="Доступно две секунды", **TARGET)
        rev = record(self.db, self.key, rev, [failed])
        blocked = self.plan()
        self.assertEqual(blocked["reason"], "already_attempted")
        self.assertIsNone(blocked["recommended"])
        last = blocked["observations"][-1]
        self.assertFalse(last["used"])
        self.assertEqual(last["reason"], "failed")
        for field, cap in [("max_seconds", 1), ("max_risk", 0), ("max_cost", 2)]:
            answer = self.plan(retry_failed=["deadline"], compare_history=True, **{field: cap})
            self.assertIsNone(answer["recommended"])
            self.assertEqual(answer["reason"], field)
        retry = self.plan(retry_failed=["deadline"], max_seconds=2)
        self.assertEqual(retry["recommended"], "test.west")
        self.assertEqual(retry["ranked"][0]["sources"], 0)
        self.assertTrue(retry["attempts"][-1]["retry_requested"])
        self.reject(rev)

    def test_one_counterexample_cannot_prove_a_positive_outcome_or_remove_two_alternatives(self):
        contrary, trial = measure(self.root, "south", archive=True)
        contrary.update(claim="north", stance="contradicts")
        # "on" у южного канала исключает и северный, и западный.
        # Отрицательный замер только северного не подтверждает этот исход.
        record(self.db, self.old, 3, [contrary, trial])
        report = self.plan()
        self.assertEqual(report["recommended"], "test.north")
        self.assertEqual(report["observations"][0]["reason"], "ambiguous_evidence")
        self.assertFalse(report["observations"][0]["used"])
        record(self.db, self.key, 3, [contrary, trial])
        local = self.plan()
        self.assertIsNone(local["recommended"])
        self.assertNotIn("west", local["excluded_hypotheses"])
        self.assertEqual(local["reason"], "review_attempt_source")

    def test_two_left_is_a_distinction_not_direct_and_bad_maps_cannot_rescue_one(self):
        rev = record(self.db, self.key, 3, measure(self.root, "north"))
        two = self.plan()
        self.assertEqual(two["remaining_hypotheses"], ["south", "west"])
        self.assertEqual(two["reason"], "ranked")
        self.assertNotIn("target", two)
        record(self.db, self.key, rev, measure(self.root, "south"))
        link, = self.policy["confirmations"]
        for links, expected in (([], "missing_confirmation"), ([link, link], "ambiguous_confirmation"),
                                ([dict(link, outcome="off")], "invalid_confirmation"),
                                ([dict(link, experiment="absent")], "invalid_confirmation")):
            answer = self.plan(policy=dict(self.policy, confirmations=links))
            self.assertIsNone(answer["recommended"])
            self.assertEqual(answer["reason"], expected)
        self.assertIsNone(self.plan(policy=None)["recommended"])

    def test_profile_removed_or_changed_and_command_race(self):
        self.exclude_two()
        before = snapshot(self.db.path)
        missing = Store(self.db.path).recommend(self.key, **self.options)
        self.assertEqual(missing["reason"], "profile_issue")
        self.assertIsNone(missing["recommended"])
        profile = self.root / "watch.json"
        old = profile.read_bytes()
        profile.write_bytes(old.replace(b'"path": "west"', b'"path": "archive"'))
        with self.assertRaises((ConflictError, ValueError)):
            self.plan()
        self.assertIsNone(journal(self.root).recommend(self.key, **self.options)["recommended"])
        profile.write_bytes(old)
        observe = self.db._observe

        def observe_then_change():
            result = observe()
            (self.root / "south").write_bytes(b"1")
            return result

        with patch.object(self.db, "_observe", side_effect=observe_then_change), self.assertRaises(ConflictError):
            self.plan()
        self.assertEqual(before, snapshot(self.db.path))
        self.assertNotIn("Контрольный замер", canonical(self.plan()))
