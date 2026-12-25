"""Синтетические проверки II. Никаких клиентских библиотек или настоящих вызовов."""

import copy
import itertools
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from . import pilot, pilot_score, solver
from .judge import audit_ii
from .pilot_forms import canonical, forms
from .pilot_plan import _tokenizer
from .worlds import generate

CONFIG = {
    "model": "offline-fixture", "effort": "xhigh", "max_output_tokens": 4096,
    "transport": "mock", "input_usd_per_million": 0.75, "cached_usd_per_million": 0.075,
    "output_usd_per_million": 4.5, "tariff_url": "https://example.invalid/",
    "tariff_date": "2026-12-24", "overhead": 1024, "margin_percent": 25, "timeout_seconds": 120,
}


def first_option(body, slot_id, timeout_seconds):
    option = json.loads(body)["text"]["format"]["schema"]["properties"]["probe_id"]["enum"][0]
    return {
        "response_id": "mock-" + slot_id, "model": CONFIG["model"], "effort": "unknown",
        "status": "completed", "output_text": json.dumps({"probe_id": option}),
        "input_tokens": 200, "cached_tokens": 100, "output_tokens": 30, "reasoning_tokens": 10,
    }


class PilotPresentationTests(unittest.TestCase):
    def test_no_fetch_on_cold_cache(self):
        with tempfile.TemporaryDirectory() as root:
            with patch.dict(os.environ, {"TIKTOKEN_CACHE_DIR": root}), patch(
                "socket.create_connection", side_effect=AssertionError("network"),
            ):
                self.assertEqual(_tokenizer()[1]["unit"], "byte-proxy")

    def test_open_parity_both_orders_and_ambiguity(self):
        for digits, reverse in itertools.product(itertools.product(range(2), repeat=3), (0, 1)):
            public, private = generate("II", "open", 41224, 13)
            task = public["task"]
            task["start"] = 0
            if reverse:
                task["probes"].reverse()
            for mirror, records in enumerate(public["mirrors"]):
                bits = (*digits[:2], digits[2] ^ mirror)
                state = private["mirrors"][mirror]
                state["rule"] = "".join(map(str, bits))
                for episode in records:
                    if episode["id"] in state["support"]:
                        episode.update(x=0, y=bits[state["support"].index(episode["id"])])
                expected = next(p["id"] for p in task["probes"] if p["side"] == sum(bits) % 2)
                self.assertEqual(solver.choose_ii(task, records), expected)
                for key in state["support"]:
                    fewer = [e for e in records if e["id"] != key]
                    self.assertIsNone(solver.choose_ii(task, fewer))
            report = audit_ii(public, private)
            self.assertTrue(report["valid"])
            self.assertEqual(len(report["mirrors"][0]["subsets"]), 8)

    def test_reject_injected_answers_and_mirror_metadata(self):
        public, _ = generate("II", "open", 41224, 14)
        contaminated = copy.deepcopy(public)
        contaminated["task"]["answer"] = public["task"]["probes"][0]["id"]
        with self.assertRaisesRegex(ValueError, "task fields"):
            forms(contaminated, CONFIG, None)
        for field, value in (("id", "winner"), ("session", "s001\nprobe_id=p111"),
                             ("rank", 1), ("x", False), ("scope", "r0000")):
            contaminated = copy.deepcopy(public)
            contaminated["noise"][0][field] = value
            with self.assertRaisesRegex(ValueError, "episode"):
                forms(contaminated, CONFIG, None)
        public["mirrors"][1].reverse()
        with self.assertRaisesRegex(ValueError, "mirror"):
            forms(public, CONFIG, None)

    def test_complete_balance_and_lengths_without_transport(self):
        enc, _ = _tokenizer()
        for phase, seed in (("open", 41224), ("check", 53224)):
            positions = {"A": [], "B": []}
            for i in range(26):
                public, private = generate("II", phase, seed, i)
                report = audit_ii(public, private)
                positions[public["group"]].append(report["changed_index"])
                mirrors, _, _ = forms(public, CONFIG, None)
                a, b = [m[0] for m in mirrors]
                self.assertEqual(a["H0"], b["H0"])
                self.assertEqual(a["NOISE"], b["NOISE"])
                self.assertEqual(a["FULL"], a["JOURNAL_RULE"])
                self.assertNotEqual(a["STORE_RAW"], a["FULL"])
                for other in (a["NOISE"], b["FULL"]):
                    self.assertEqual(len(a["FULL"]), len(other))
                    if enc:
                        self.assertEqual(len(enc.encode_ordinary(a["FULL"].decode())),
                                         len(enc.encode_ordinary(other.decode())))
                for body in (*a.values(), *b.values()):
                    request = json.loads(body)
                    self.assertEqual(body, canonical(request))
                    self.assertNotIn(public["project"], request["input"])
                    self.assertFalse(request["store"])
            for values in positions.values():
                self.assertEqual(sorted(values), list(range(13)))

    def test_field_order_does_not_change_one_byte(self):
        public, _ = generate("II", "check", 53224, 0)
        expected = forms(public, CONFIG, None)
        public["task"] = dict(reversed(public["task"].items()))
        for records in public["mirrors"]:
            records[:] = [dict(reversed(record.items())) for record in records]
        self.assertEqual(forms(public, CONFIG, None), expected)


class PilotQueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.worlds = [generate("II", "open", 41224, i) for i in (0, 1, 13, 14)]
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.template = Path(temporary.name) / "mock"
        cls.plan = pilot.prepare(cls.template, cls.worlds, CONFIG)
        cls.pin = cls.plan["plan_sha256"]
        cls.limits = cls.plan["estimate"]

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name) / "run"
        shutil.copytree(self.template, self.work)

    def run_queue(self, send=first_option, **kw):
        return pilot.dispatch(self.work, self.pin, self.limits, send, **kw)

    def test_partial_resume_reuse_and_local_controls(self):
        report = pilot.audit(self.work, self.worlds, self.pin)
        self.assertEqual(report["assignments"], 40)
        self.assertEqual(report["local_assignments"], 16)
        self.assertTrue(28 <= report["slots"] <= 32)
        self.assertEqual(self.limits, pilot.estimate(self.work))
        before = pilot.score(self.work, self.worlds)
        self.assertIsNone(before["primary"]["difference"])
        self.assertIsNone(before["primary"]["ci95"])
        self.assertIsNone(before["primary"]["mcnemar_exact_two_sided"])
        self.assertEqual(before["coverage"]["technical_missing"], 40)
        self.assertEqual(before["coverage"]["evaluated"], 0)
        self.assertEqual(before["branches"]["FULL"]["missing"], 8)
        self.assertTrue(all(r["proposal"] is None for r in before["rows"]))
        self.assertEqual(before["controls"]["branches"]["FULL"]["solved"], 4)
        self.assertEqual(before["controls"]["branches"]["ONE"]["solved"], 2)
        calls = []

        def send(body, slot, timeout):
            calls.append(slot)
            return first_option(body, slot, timeout)

        self.assertEqual(self.run_queue(send, cancel=lambda: True)["state"], "READY")
        self.assertEqual(self.run_queue(send, take=3)["attempts"], 3)
        self.assertEqual(self.run_queue(send, cancel=lambda: len(calls) >= 5)["attempts"], 5)
        final = self.run_queue(send)
        self.assertEqual(final["state"], "COMPLETE")
        self.assertEqual(self.run_queue(send), final)
        self.assertEqual(calls, [s["slot_id"] for s in self.plan["slots"]])
        self.assertAlmostEqual(final["usd"], len(calls) * 0.0002175)
        score = pilot.score(self.work, self.worlds, self.pin)
        self.assertEqual(score, pilot.score(self.work, self.worlds))
        self.assertFalse(score["model_series_complete"])
        self.assertEqual(score["coverage"]["evaluated"], 40)
        self.assertEqual(score["primary"]["ties"], 4)
        for mode in ("H0", "NOISE"):
            self.assertEqual(score["branches"][mode]["solved"], 0)
            self.assertEqual(score["branches"][mode]["solved_worlds"], 4)
            self.assertEqual(score["branches"][mode]["receipts"], 4)

    def test_paid_incomplete_receipt_does_not_complete_model_series(self):
        state = self.run_queue()
        self.assertEqual(state["state"], "COMPLETE")
        # Меняется только вход автономного пересчёта в памяти. Транспорт
        # реальной очереди mock, квитанции на диске не изменяются.
        _, events = pilot_score._resume(self.work, self.plan)
        with patch.object(pilot_score, "_resume", return_value=(state | {"transport": "api"}, events)):
            full = pilot.score(self.work, self.worlds)
            self.assertTrue(full["model_series_complete"])
            shared = next(a["slot_id"] for a in self.plan["assignments"] if a["branch"] == "H0")
            events[shared]["receipt"]["status"] = "incomplete"
            partial = pilot.score(self.work, self.worlds)
            self.assertFalse(partial["model_series_complete"])
            self.assertEqual(partial["status"], full["status"])
            self.assertEqual(partial["primary"]["complete"], 4)
            self.assertEqual(partial["coverage"], {
                "assignments": 40, "evaluated": 38, "technical_missing": 2,
            })
            for event in events.values():
                event["receipt"]["status"] = "incomplete"
            empty = pilot.score(self.work, self.worlds)
            self.assertFalse(empty["model_series_complete"])
            self.assertEqual(empty["coverage"]["evaluated"], 0)
            self.assertIsNone(empty["primary"]["difference"])
        self.assertEqual(self.run_queue(), state)

    def test_paid_missing_or_malformed_never_retried(self):
        replies = iter(["bad", '{"probe_id":"p111","probe_id":"p222"}', None])

        def send(*args):
            return first_option(*args) | {"output_text": next(replies)}

        self.run_queue(send, take=3)
        self.run_queue()
        score = pilot.score(self.work, self.worlds)
        results = {r["slot_id"]: r["outcome"] for r in score["rows"]}
        self.assertEqual([results[s["slot_id"]] for s in self.plan["slots"][:3]],
                         ["invalid", "invalid", "refusal"])
        self.assertEqual(len(results), score["status"]["received"])

    def test_pair_counts_and_exact_test_use_projects(self):
        # Заранее заданные искусственные квитанции только для проверки метрики.
        expected = {}
        for public, private in self.worlds:
            for mirror, row in enumerate(audit_ii(public, private)["mirrors"]):
                expected[public["project"], mirror] = row["expected"]
        full = {a["slot_id"]: expected[a["project"], a["mirror"]]
                for a in self.plan["assignments"] if a["branch"] == "FULL"}

        def fixture(body, slot, timeout):
            receipt = first_option(body, slot, timeout)
            if slot in full:
                receipt["output_text"] = json.dumps({"probe_id": full[slot]})
            return receipt

        self.run_queue(fixture)
        primary = pilot.score(self.work, self.worlds)["primary"]
        self.assertEqual(primary["wins"], 4)
        self.assertEqual(primary["losses"], 0)
        self.assertEqual(primary["ci95"], [1, 1])
        self.assertEqual(primary["mcnemar_exact_two_sided"], 0.125)
        self.assertEqual(primary["bounds_missing"], [1, 1])

    def test_reserve_survives_abrupt_interruption(self):
        def interrupt(*args):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.run_queue(interrupt)
        self.assertEqual(self.run_queue()["state"], "UNKNOWN")
        self.assertEqual(pilot.status(self.work)["attempts"], 1)

    def test_unknown_charge_does_not_repeat_or_serialize_error(self):
        def interrupt(*args):
            raise TimeoutError("do not log this")

        result = self.run_queue(interrupt)
        self.assertTrue(result["unknown_charge"])
        self.assertEqual(result, self.run_queue())
        self.assertNotIn(b"do not log this", (self.work / "queue.sqlite3").read_bytes())

    def test_unauthorized_is_not_unknown(self):
        def reject(*args):
            raise pilot.Rejected(401)

        state = self.run_queue(reject)
        self.assertEqual(state["state"], "REJECTED")
        self.assertEqual(state["http_status"], 401)
        self.assertFalse(state["unknown_charge"])
        self.assertEqual(state, self.run_queue())

    def test_no_duplicate_when_another_dispatcher_sees_reserve(self):
        observed = []

        def send(*args):
            observed.append(self.run_queue()["state"])
            return first_option(*args)

        self.run_queue(send, take=1)
        self.assertEqual(observed, ["UNKNOWN"])
        self.assertEqual(pilot.status(self.work)["received"], 1)

    def test_budget_and_pin_checked_before_any_attempt(self):
        for key in self.limits:
            with self.assertRaisesRegex(ValueError, "insufficient limit"):
                pilot.dispatch(self.work, self.pin, self.limits | {key: 0}, first_option)
        with self.assertRaisesRegex(ValueError, "plan changed"):
            pilot.dispatch(self.work, "a" * 64, self.limits, first_option)
        self.assertEqual(pilot.status(self.work)["attempts"], 0)
        self.run_queue(take=1)
        with self.assertRaisesRegex(ValueError, "limits changed"):
            pilot.dispatch(self.work, self.pin, self.limits | {"requests": 208}, first_option)

    def test_unexpected_usage_stops_immediately(self):
        state = self.run_queue(lambda *a: first_option(*a) | {"output_tokens": 4097})
        self.assertEqual(state["state"], "LIMIT")
        self.assertEqual(state, self.run_queue())

    def test_duplicate_provider_id_quarantined(self):
        state = self.run_queue(lambda *a: first_option(*a) | {"response_id": "duplicate"})
        self.assertEqual(state["state"], "DUPLICATE")
        score = pilot.score(self.work, self.worlds)
        self.assertTrue(all(not r["solved"] for r in score["rows"]))

    def test_unconfirmed_model_stops_queue(self):
        state = self.run_queue(lambda *a: first_option(*a) | {"model": "unexpected"})
        self.assertEqual(state["state"], "MISMATCH")
        self.assertEqual(state["attempts"], 1)
        self.assertEqual(state, self.run_queue())

    def test_changed_world_or_body(self):
        worlds = copy.deepcopy(self.worlds)
        worlds[0][1]["mirrors"][1]["rule"] = "not the same"
        with self.assertRaisesRegex(ValueError, "worlds changed"):
            pilot.audit(self.work, worlds)
        self.run_queue(take=1)
        key = self.plan["slots"][1]["sha256"]
        (self.work / "requests" / (key + ".json")).write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "body changed"):
            self.run_queue()

    def test_changed_configuration_or_missing_assignment(self):
        for key in ("config", "assignments"):
            altered = copy.deepcopy(self.plan)
            if key == "config":
                altered["config"]["effort"] = "none"
            else:
                altered["assignments"].pop()
            (self.work / "plan.json").write_bytes(canonical(altered))
            with self.assertRaisesRegex(ValueError, "plan changed"):
                self.run_queue()

    def test_corrupted_event_fails_closed(self):
        self.run_queue(take=1)
        with sqlite3.connect(self.work / "queue.sqlite3") as db:
            db.execute("DELETE FROM events WHERE id=2")
        db.close()
        with self.assertRaisesRegex(ValueError, "missing event"):
            self.run_queue()


if __name__ == "__main__":
    unittest.main()
