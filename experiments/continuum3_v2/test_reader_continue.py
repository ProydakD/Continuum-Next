"""Имитация 35 разрешённых чтений. Никакого .env, сокетов и сетевых подпроцессов."""
from importlib.util import find_spec
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from . import budget, reader, reader_access as access, reader_continue as follow, reader_transport as transport
from .protocol import digest, encode, fingerprint, load, save


def response(body):
    answer = reader._measure(dict(request=body), False)["answer"]
    return dict(model=budget.MODEL, status="completed", usage=dict(input_tokens=1024, output_tokens=120),
                output=[dict(type="message", content=[dict(type="output_text", text=encode(answer))])])


@unittest.skipUnless(find_spec("httpx"), "optional pilot transport")
class Continuation(unittest.TestCase):
    def setUp(self):
        import httpx

        self.httpx = httpx
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))
        self.enterContext(patch.dict("os.environ", {"OPENAI_API_KEY": "unused"}))
        self.key = self.enterContext(patch.object(transport, "project_key", return_value="fixture-only"))
        self.send = self.enterContext(patch.object(subprocess, "run", side_effect=AssertionError("worker")))
        self.post = self.enterContext(patch.object(httpx, "post", side_effect=AssertionError("network")))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "reader"
        shutil.copytree(access.FOLDER, self.root, ignore=shutil.ignore_patterns("offline", "slots"))
        self.enterContext(patch.object(access, "FOLDER", self.root))
        self.folder = self.root / "continuation/slots"
        now = load(self.root / "continuation/project-access.reserve")["started"] + 1
        self.enterContext(patch("time.time", return_value=now))
        plan, _, self.slots = follow.inputs()
        self.params = dict(live=True, approval=digest(plan))

    def test_exact_suffix_resume_and_recompute(self):
        sent = []

        def simulate(cmd, **kwargs):
            i = len(sent) + 1
            self.assertEqual(kwargs["timeout"], budget.SECONDS)
            self.assertEqual(kwargs["env"]["OPENAI_API_KEY"], "fixture-only")
            self.assertNotIn("fixture-only", str(cmd))
            booking = load(self.folder / f"slot-{i:02}.reserve")
            self.assertEqual((booking["index"], booking["input_tokens"], booking["output_tokens"]), (i, 16384, 900))
            self.assertEqual(kwargs["input"], encode(self.slots[i]["request"]).encode())
            sent.append(digest(self.slots[i]["request"]))
            with patch("sys.stdin", io.StringIO(kwargs["input"].decode())), \
                    patch("sys.stdout", new_callable=io.StringIO) as stdout, \
                    patch.dict("os.environ", {"OPENAI_API_KEY": "fixture-only"}):
                transport._worker()
            return subprocess.CompletedProcess(cmd, 0, stdout=stdout.getvalue().encode())

        def reply(url, **kwargs):
            self.assertEqual(url, "https://api.openai.com/v1/responses")
            self.assertFalse(kwargs["trust_env"] or kwargs["follow_redirects"])
            self.assertEqual(kwargs["timeout"], 60)
            self.assertEqual(kwargs["headers"], {"Authorization": "Bearer fixture-only"})
            request = self.httpx.Request("POST", url, json=kwargs["json"])
            self.assertEqual(request.content, encode(self.slots[len(sent)]["request"]).encode())
            return self.httpx.Response(200, json=response(kwargs["json"]))

        self.send.side_effect = simulate
        self.post.side_effect = reply
        self.assertEqual(follow.execute("run", stop_after=3, **self.params)["pending"], list(range(4, 36)))
        before = fingerprint(self.folder.iterdir())
        with self.assertRaisesRegex(ValueError, "incomplete"):
            follow.execute("audit")
        result = follow.execute("resume", **self.params)
        self.assertEqual(fingerprint(self.folder / p for p in before), before)
        self.assertEqual(result["unknown_usage"], [0])
        self.assertEqual(result["failed"], [0])
        self.assertEqual(result["observed"]["input_tokens"], 35 * 1024)
        self.assertEqual(result["recorded"], 35)
        self.assertEqual(result["descriptive"]["paired_grounded"]["ties"], 12)
        self.assertEqual(result["descriptive"]["by_arm"]["changed"]["protocol_ok"], 11)
        self.assertEqual(result, follow.execute("audit"))
        self.assertEqual(result, follow.execute("resume", **self.params))
        self.assertEqual(self.send.call_count, 35)
        self.assertEqual(self.post.call_count, 35)
        self.assertEqual(len(set(sent)), 35)
        self.assertNotIn(digest(self.slots[0]["request"]), sent)
        self.assertNotIn(b"fixture-only", b"".join(f.read_bytes() for f in self.folder.iterdir()))
        file = self.folder / "slot-25.json"
        row = load(file)
        row["assessment"]["action_ok"] = False
        file.unlink()
        save(file, row)
        with self.assertRaisesRegex(ValueError, "slot drift"):
            follow.execute("audit")

    def test_stop_after_uncertain_or_unapproved(self):
        for args in (dict(live=True, approval=access.ORIGINAL), dict(approval=self.params["approval"])):
            with self.assertRaisesRegex(ValueError, "approval"):
                follow.execute("run", **args)
        self.key.assert_not_called()
        with patch.object(transport, "measure", side_effect=InterruptedError) as send:
            with self.assertRaises(InterruptedError):
                follow.execute("run", **self.params)
            with self.assertRaisesRegex(ValueError, "unknown charge"):
                follow.execute("resume", **self.params)
            send.assert_called_once()
        state = follow.execute("status")
        self.assertEqual(state["uncertain"], [1])
        self.assertEqual(state["unknown_usage"], [0, 1])
        self.assertEqual(state["pending"], list(range(2, 36)))

    def test_terminal_failure_never_retried(self):
        self.send.side_effect = subprocess.TimeoutExpired("synthetic", 75)
        for command in ("run", "resume", "audit"):
            with self.assertRaisesRegex(ValueError, "do not retry"):
                follow.execute(command, **self.params)
        self.send.assert_called_once()
        state = follow.execute("status")
        self.assertEqual(state["failed"], [0, 1])
        self.assertEqual(state["stop"]["error"], "worker_timeout")
        self.assertEqual(state["recorded"], 0)

    def test_returned_version_change_ends_even_with_valid_answers(self):
        def replies():
            for idx, version in enumerate(("2026-10-10", "2026-12-01"), 1):
                row = response(self.slots[idx]["request"])
                row["model"] += "-" + version
                yield dict(transport._decode(self.httpx.Response(200, json=row), "fixture-only"), ns=5)

        with patch.object(transport, "measure", side_effect=replies()) as send:
            for command in ("run", "resume"):
                with self.assertRaisesRegex(ValueError, "stopped at slot 2"):
                    follow.execute(command, **self.params)
            self.assertEqual(send.call_count, 2)
        state = follow.execute("status")
        self.assertEqual(state["unknown_usage"], [0])
        self.assertEqual(state["observed"]["input_tokens"], 2048)
        self.assertEqual(state["stop"]["error"], "model_drift")

    def test_reject_drift_and_expiry_before_transport(self):
        with patch("time.time", return_value=load(self.root / "live/start.json")["start"] + reader.WALL):
            with self.assertRaisesRegex(ValueError, "expired"):
                follow.execute("run", **self.params)
        (self.root / "continuation/project-access.json").write_bytes(b"{}\n")
        with self.assertRaisesRegex(ValueError, "receipts drift"):
            follow.execute("run", **self.params)
        self.key.assert_not_called()
        self.send.assert_not_called()

    def test_response_safety_and_diagnostics(self):
        def decode(obj, status=200):
            return transport._decode(self.httpx.Response(status, json=obj), "fixture-only")

        ok = response(self.slots[1]["request"])
        self.assertEqual(decode(dict(ok, model="other"))["error"], "unexpected_model")
        self.assertEqual(decode(dict(ok, status="incomplete"))["error"], "incomplete")
        for usage in (dict(input_tokens=10, output_tokens=True), dict(input_tokens=10, output_tokens=901), {}, None):
            self.assertEqual(decode(dict(ok, usage=usage))["error"], "missing_or_excess_usage")
        self.assertEqual(decode(dict(error=dict(code="insufficient_quota", message="fixture-only")), 429),
                         dict(status=429, error="http", code="insufficient_quota"))
        ok["output"][0]["content"][0]["text"] = '{"secret":"fixture-only"}'
        bad = decode(ok)
        self.assertEqual(bad["error"], "unsafe_answer")
        self.assertNotIn("fixture-only", encode(bad))
