"""Только локальные фикстуры, никакой настройки клиента, ключей и сети."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from io import BytesIO
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from threading import Barrier, Lock
import unittest
from unittest.mock import patch

from . import audit_api_sol_v1 as lint
from . import dispatch, wire
from .accounting import recount
from .protocol import MODELS, calibration, canonical, decode, digest
from .queue import Queue


def reply(payload, dispatch_id, **changes):
    body = decode(payload)
    if body.get("tool_choice") == "required":
        item = dict(type="function_call", call_id="public_call", name="read_colour",
                    arguments="{}")
    else:
        text = '{"probe":"blue"}' if "text" in body else "blue"
        item = dict(type="message", role="assistant", content=[dict(type="output_text", text=text)])
    doc = dict(id="resp_" + dispatch_id, model=body["model"], service_tier="default",
               usage=dict(input_tokens=100, output_tokens=80, total_tokens=180,
                          input_tokens_details=dict(cached_tokens=4, cache_write_tokens=0),
                          output_tokens_details=dict(reasoning_tokens=60)),
               status="completed", reasoning={"effort": "xhigh"},
               output=[dict(type="reasoning", summary="never-persist-this"), item])
    return 200, canonical({**doc, **changes}), "req_fixture", {}


def rejected(code, http=429, **headers):
    payload = {"error": {"code": code, "message": "never-persist-this"}}
    return http, canonical(payload), "req_rejected", headers


def repeat_plan(n):
    plan = calibration("III")
    plan["assignments"] = [dict(plan["assignments"][0], repeat=i) for i in range(n)]
    return plan


class Offline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "fixture.sqlite"
        self.q = self.enterContext(Queue(self.db, create=True))

    def test_profile(self):
        out = lint.self_test()
        self.assertEqual((4, 16, 0), (out["valid_examples"]["records"],
                                     len(out["rejected"]), out["live_calls"]))
        self.assertEqual(MODELS["replication"], "gpt-6.2-sol")
        self.assertEqual(MODELS["primary"], "gpt-6.3-astra")

    def test_stream_and_matching_envelopes(self):
        plan = calibration("III")
        plan["assignments"][0]["body"]["instructions"] = "Текст: Ёж"
        header = dict(plan)
        items = header.pop("assignments")
        self.q.prepare(header, iter(items))
        self.q.prepare(plan)
        records = BytesIO()
        out = self.q.audit(records)
        self.assertEqual(out["plan_sha256"], digest(plan))
        wrappers = [decode(s) for s in records.getvalue().splitlines()]
        self.assertEqual(lint.audit(wrappers)["records"], 2)
        expected = {r["id"]: canonical(r["body"]) for r in wrappers}

        def mock(payload, dispatch_id):
            self.assertEqual(expected.pop(dispatch_id), payload)
            return reply(payload, dispatch_id)

        self.q.run(mock)
        self.assertFalse(expected)
        self.assertEqual(self.q.status()["unique_receipts"], 2)
        with self.assertRaises(ValueError):
            self.q.prepare(dict(plan, builder="changed"))
        with self.assertRaises(sqlite3.IntegrityError):
            with self.q.db:
                self.q.db.execute("DELETE FROM dispatch")

    def test_reject_bad_contracts_atomically(self):
        for changed in (dict(model="gpt-6.2-astra"), dict(reasoning={"effort": "low"}),
                        dict(tools=[]), dict(input=[{"role": "assistant", "content": "foreign"}]),
                        dict(truncation="auto"), dict(previous_response_id="foreign"),
                        dict(store=True), dict(max_tokens=42)):
            plan = calibration("III")
            plan["assignments"][1]["body"].update(changed)
            with self.subTest(fields=list(changed)), self.assertRaises(ValueError):
                self.q.prepare(plan)
            self.assertEqual(self.q.db.execute("SELECT COUNT(*) FROM dispatch").fetchone()[0], 0)
        plan = calibration("VI")
        plan["contracts"]["read"]["tools"].clear()
        with self.assertRaises(ValueError):
            self.q.prepare(plan)
        plan = calibration("III")
        del plan["contracts"]["choice"]["text"]["format"]["schema"]["additionalProperties"]
        with self.assertRaises(ValueError):
            self.q.prepare(plan)
        plan = calibration("VI")
        plan["assignments"][1]["body"] = deepcopy(plan["assignments"][1]["body"])
        plan["assignments"][1]["body"]["tools"][0]["description"] = "changed"
        with self.assertRaises(ValueError):
            self.q.prepare(plan)

    def test_vi_call_and_step_are_local(self):
        self.q.prepare(calibration("VI"))
        self.q.run(reply)
        previous = list(self.q.receipts())
        parent = previous[0]["dispatch_id"]
        with self.assertRaises(ValueError):
            self.q.append(dict(parent=parent, phase="answer", outputs=[
                dict(type="function_call_output", call_id="foreign", output="blue")]))
        self.assertEqual(self.q.append_calibration(), 2)
        self.assertEqual(self.q.append_calibration(), 0)

        def follow(payload, dispatch_id):
            history = decode(payload)["input"]
            self.assertEqual(len(history), 3)
            self.assertEqual(history[1]["type"], "function_call")
            self.assertEqual(history[2], dict(type="function_call_output",
                                               call_id="public_call", output="blue"))
            self.assertNotIn(b"never-persist-this", payload)
            return reply(payload, dispatch_id)

        self.q.run(follow, workers=2)
        self.assertEqual(self.q.audit()["records"], 4)
        after = list(self.q.receipts())
        self.assertEqual(after[2]["parent"], parent)
        self.assertNotIn(b"never-persist-this", canonical(after))
        self.assertTrue(all(r["result"]["format_valid"] for r in after))

    def test_duplicate_bodies_are_distinct_assignments(self):
        self.q.prepare(repeat_plan(3))
        self.q.run(reply)
        items = list(self.q.receipts())
        self.assertEqual(len({r["body_sha256"] for r in items}), 1)
        self.assertEqual(len({r["assignment_id"] for r in items}), 3)
        self.assertEqual(self.q.status()["unique_receipts"], 3)
        self.assertEqual(recount(self.q)["groups"][0]["tokens"]["nonreasoning_output_tokens"], 60)

    def test_duplicate_ack_never_credits_another_replica(self):
        self.q.prepare(repeat_plan(2))
        self.q.run(lambda payload, dispatch_id: reply(payload, dispatch_id, id="resp_same"))
        receipts = list(self.q.receipts())
        self.assertFalse(receipts[1]["result"]["format_valid"])
        self.assertEqual(self.q.status()["unique_receipts"], 1)
        group = recount(self.q)["groups"][0]
        self.assertEqual((1, 1, None), (group["unique_receipts"], group["duplicate_receipts"],
                                        group["total_usd"]))

    def test_stop_before_dispatch_and_after_persist_before_score(self):
        self.q.prepare(repeat_plan(1))
        with patch.object(self.q, "check_item", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.q.run(lambda *_: self.fail("not claimed"))
        self.assertEqual(next(self.q.receipts())["state"], "prepared")
        with Queue(self.db) as second:
            second.run(reply)
        with Queue(self.db) as third:
            third.run(lambda *_: self.fail("duplicate after commit"))
            self.assertEqual(next(third.receipts())["result"]["parsed"], {"probe": "blue"})
            self.assertEqual(third.status()["unique_receipts"], 1)

    def test_sending_gap_not_redispatched(self):
        self.q.prepare(repeat_plan(2))
        with patch.object(dispatch, "finish", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.q.run(reply)
        with Queue(self.db) as resume:
            resume.run(reply)
            first, second = list(resume.receipts())
            self.assertEqual([first["state"], second["state"]], ["sending", "terminal"])
            with self.assertRaises(ValueError):
                resume.retry(first["dispatch_id"])
            self.assertIsNone(recount(resume)["groups"][0]["total_usd"])

    def test_lost_reply_and_unknown_outcome(self):
        self.q.prepare(repeat_plan(2))
        calls = []

        def send(payload, dispatch_id):
            calls.append(dispatch_id)
            if len(calls) == 1:
                raise ConnectionResetError()
            return reply(payload, dispatch_id)

        self.q.run(send)
        self.q.run(send)
        self.assertEqual(len(calls), 2)
        with self.assertRaises(ValueError):
            self.q.retry(calls[0])
        self.assertEqual(next(self.q.receipts())["result"]["transport"], "unknown")

    def test_physical_restart(self):
        # Отдельный Python без наследования профиля/переменных с доступом. os._exit
        # исключает штатное закрытие SQLite, включая финальный checkpoint WAL.
        runner = """
import os, sys
from transport.queue import Queue
from transport.test_transport import repeat_plan, reply
q = Queue(sys.argv[1])
phase = sys.argv[2]
if phase == 'prepared':
    q.prepare(repeat_plan(2))
    os._exit(17)
def send(payload, dispatch):
    if phase == 'lost':
        os._exit(18)
    return reply(payload, dispatch)
q.run(send)
os._exit(19)
"""
        for phase, code in (("prepared", 17), ("lost", 18), ("persisted", 19)):
            child = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", runner,
                                    str(self.db), phase], cwd=Path(__file__).resolve().parents[1],
                                   env={"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" else {},
                                   capture_output=True)
            self.assertEqual(child.returncode, code, child.stderr)
        with Queue(self.db) as resume:
            resume.run(lambda *_: self.fail("duplicate on restart"))
            self.assertEqual(resume.status()["unresolved"], {"primary": 1})
            self.assertEqual(resume.status()["unique_receipts"], 1)

    def test_competing_connections(self):
        self.q.prepare(repeat_plan(8))
        mutex, synchronized = Lock(), Barrier(2)
        seen = []

        def worker():
            called = False

            def send(payload, dispatch_id):
                nonlocal called
                if not called:
                    called = True
                    synchronized.wait(timeout=10)
                with mutex:
                    seen.append(dispatch_id)
                return reply(payload, dispatch_id)

            with Queue(self.db) as q:
                return q.run(send, workers=2)

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(worker) for _ in range(2)]
            for job in jobs:
                job.result()
        self.assertEqual((len(seen), len(set(seen)), self.q.status()["unique_receipts"]),
                         (8, 8, 8))

    def test_retry_after_is_an_explicit_new_attempt(self):
        self.q.prepare(repeat_plan(1))
        now = [10.]
        calls = []

        def send(payload, dispatch_id):
            calls.append((now[0], dispatch_id))
            if len(calls) == 1:
                return rejected("rate_limit_exceeded", **{"retry-after": "5", "private": "omit"})
            return reply(payload, dispatch_id)

        with (patch.object(wire, "time", side_effect=lambda: now[0]),
              patch.object(dispatch, "time", side_effect=lambda: now[0]),
              patch.object(dispatch, "sleep", side_effect=lambda n: now.__setitem__(0, now[0]+n))):
            self.q.run(send)
        first, second = list(self.q.receipts())
        self.assertEqual(first["assignment_id"], second["assignment_id"])
        self.assertEqual(first["result"]["rate_limits"], {"retry-after": "5"})
        self.assertEqual(calls, [(10., first["dispatch_id"]), (15., second["dispatch_id"])])
        self.assertEqual(second["attempt"], 2)
        self.assertEqual(self.q.audit()["records"], 2)
        self.assertEqual(self.q.status()["unique_receipts"], 1)

    def test_quota_blocks_only_affected_reader(self):
        plan = calibration("III")
        plan["assignments"].insert(1, dict(plan["assignments"][0], repeat=1))
        self.q.prepare(plan)

        def send(payload, dispatch_id):
            if decode(payload)["model"] == MODELS["primary"]:
                return rejected("insufficient_quota")
            return reply(payload, dispatch_id)

        self.q.run(send)
        self.q.run(lambda *_: self.fail("blocked role"))
        gate = self.q.status()["gates"]["primary"]
        self.assertEqual(gate["category"], "quota")
        self.assertEqual(self.q.status()["unique_receipts"], 1)
        self.q.retry(gate["blocked_by"])
        self.q.run(reply)
        self.assertEqual(self.q.status()["unique_receipts"], 3)
        self.assertEqual(self.q.audit()["records"], 4)

    def test_errors_and_incomplete_output_are_not_successes(self):
        row = calibration("III")["assignments"][0]
        changed = wire.project(row, *reply(canonical(row["body"]), "id",
                                           model=MODELS["replication"]))
        self.assertFalse(changed["profile_match"])
        self.assertEqual(changed["reason"], "profile_mismatch")
        self.assertTrue(changed["format_valid"])
        for http, reason in ((400, "unsupported_parameter"), (401, "invalid_api_key"),
                             (403, "permission_denied"), (404, "model_not_found")):
            item = wire.project(row, *rejected(reason, http))
            self.assertEqual((item["transport"], item["reason"]), ("rejected", reason))
            self.assertNotIn(b"never-persist-this", canonical(item))
        for content, reason in (([{"type": "output_text", "text": "{}"}], "invalid_format"),
                                ([{"type": "refusal", "refusal": "test"}], "refusal")):
            payload = reply(canonical(row["body"]), "id",
                            output=[dict(type="message", role="assistant", content=content)])
            item = wire.project(row, *payload)
            self.assertEqual(item["status"], "completed")
            self.assertFalse(item["format_valid"])
            self.assertEqual(item["reason"], reason)
        item = wire.project(row, *reply(canonical(row["body"]), "id", status="incomplete",
                                        incomplete_details={"reason": "content_filter"}))
        self.assertEqual(item["reason"], "content_filter")
        self.assertFalse(item["format_valid"])
