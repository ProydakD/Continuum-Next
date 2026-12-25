"""Открытые искусственные ответы, не квитанции провайдеров."""

import json
import unittest
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from unittest.mock import Mock, patch

from .controllers import execute, plan
from .protocol import Adviser, MODELS, SKIP, canonical, digest, eligible, parse, prepare
from .queue import project
from .series import Metrics, Study, advice, native_path, requests, run, sandbox_choice


def world(swapped=True):
    return dict(project="project-a", case="one", visible=dict(
        domain="private-domain", task="local-task", scope="tenant-a", version="build1", slice="slice1",
        probes=["never-transmit-a", "never-transmit-b"], old=0, reserve=2,
        stock=[14, 8], kit=[2, 1], demand=5, path=["test"], signal=[1], allowed=True,
        history=[dict(group="test", cue=1, before=0, after=1)]),
        private=dict(family="hidden-label", current=3, responses=[
            dict(status="empty", reserve=None), dict(status="fresh", reserve=3)
        ][::1 if swapped else -1]))


def wire(ticket, *, key=None, confidence=.9, analogy=.2):
    """Фиктивный HTTP-конверт строго известной формы; ни одного сетевого вызова."""
    provider = ticket["provider"]
    body = ticket["body"]
    packet = body["input"][0]["content"][0]["data"] if provider == "decisions" else parse(body["input"])
    ids = [option["id"] for option in packet["options"]] + [SKIP]
    chosen = ids[0] if key is None else key
    rows = [dict(value=alias, probability=.8 if alias == chosen else .2 / (len(ids) - 1))
            for alias in reversed(ids)]
    item = dict(choice=chosen, probabilities=rows, confidence=confidence)
    reply = dict(model=MODELS[provider], id="synthetic", usage=dict(
        input_tokens=100, output_tokens=20, input_tokens_details=dict(cached_tokens=20, cache_write_tokens=10)))
    if provider == "decisions":
        reply["answers"] = [dict(name="first_probe", type="choice", **item)]
        if packet["analogy"]:
            reply["answers"].insert(0, dict(name="analogy", type="predicate", probability=analogy))
    else:
        if packet["analogy"]:
            item["analogy"] = analogy
        reply.update(status="completed", output=[
            dict(type="reasoning", summary="never-save-this"),
            dict(type="message", role="assistant", status="completed",
                 content=[dict(type="output_text", text=canonical(item))])])
    return reply


def fixture(ticket, **kwargs):
    response = project(ticket, 200, {}, canonical(wire(ticket, **kwargs)))
    return dict(response, ticket_sha256=digest(ticket), dispatch_id="synthetic-offline")


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.row = world()
        self.frame = plan("IV", self.row["visible"], [], "stable-sample", 0)
        self.s = self.frame.snapshot
        self.options = self.frame.candidates
        self.ticket, self.names = prepare("decisions", self.s, self.options)

    def test_same_input_no_ids_labels_or_ranking(self):
        other, names = prepare("astra", self.s, self.options)
        self.assertEqual(self.names, names)
        choices = self.ticket["body"]
        self.assertEqual(choices["input"][0]["content"][0]["data"], parse(other["body"]["input"]))
        self.assertEqual({"model", "input", "questions"}, set(choices))
        self.assertEqual(other["body"]["reasoning"], {"effort": "xhigh"})
        self.assertIs(other["body"]["store"], False)
        self.assertEqual("disabled", other["body"]["truncation"])
        self.assertEqual(other["body"]["text"]["format"]["type"], "json_schema")
        self.assertNotIn("tools", other["body"])
        self.assertNotIn("max_output_tokens", other["body"])
        for secret in ("hidden-label", "never-transmit", "private-domain", "tenant-a", "local-task",
                       "stable-sample", "build1", "slice1", "primary", "ranking", "responses"):
            self.assertNotIn(secret, canonical([choices, other["body"]]))
        reversed_ticket, renamed = prepare("decisions", self.s, self.options, True)
        self.assertEqual(self.names, renamed)
        left = choices["questions"][0]["choices"][:-1]
        self.assertEqual(left[::-1], reversed_ticket["body"]["questions"][0]["choices"][:-1])
        self.assertNotEqual(self.names, prepare("decisions", replace(self.s, nonce="replica"), self.options)[1])
        with self.assertRaises(ValueError):
            prepare("astra", replace(self.s, context=(("send this!",),)), self.options)

    def test_skip_before_lookup(self):
        lookup = Mock(side_effect=AssertionError("not a choice"))
        provider = Adviser("decisions", lookup)
        for kwargs in (dict(allowed=False), dict(remaining=0), dict(stop="must_stop"), dict(used=(0,)),
                       dict(scope="tenant-b"), dict(condition="different"), dict(version="build2"),
                       dict(state=""), dict(context=())):
            with self.subTest(kwargs=kwargs):
                self.assertEqual("unavailable", provider.advise(replace(self.s, **kwargs), self.options)["kind"])
        for kwargs in (dict(prerequisites=False), dict(revoked=True), dict(allowed=False), dict(age=1),
                       dict(method="new-command"), dict(scope="wrong"), dict(cost=0), dict(version="wrong"),
                       dict(condition="wrong"), dict(key=1)):
            pool = (replace(self.options[0], **kwargs), self.options[1])
            self.assertEqual("unavailable", provider.advise(self.s, pool)["kind"])
        self.assertEqual("insufficient_options", eligible(self.s, self.options[:1])[1])
        self.assertEqual("unavailable", Adviser().advise(self.s, self.options)["kind"])
        lookup.assert_not_called()

    def test_exact_replay_valid_refusal_and_stale(self):
        for provider in MODELS:
            ticket, names = prepare(provider, self.s, self.options)
            for pick in (next(iter(names)), SKIP):
                reply = fixture(ticket, key=pick)
                self.assertNotIn("never-save-this", canonical(reply))
                obj = Adviser(provider, lambda _: reply)
                result = obj.advise(self.s, self.options)
                self.assertEqual("abstain" if pick == SKIP else "proposal", result["kind"])
                self.assertEqual(pick, result["selected"])
                self.assertEqual(.9, result["confidence"])
                self.assertEqual(.8, result["probabilities"][pick])
                self.assertEqual(.2, result["analogy"])
                for current, options in [
                    (replace(self.s, state="withdrawn"), self.options),
                    (self.s, (self.options[0], replace(self.options[1], cost=4))),
                    (replace(self.s, version="build3"), tuple(replace(o, version="build3") for o in self.options)),
                ]:
                    self.assertEqual("missing_exact_receipt", obj.advise(current, options)["reason"])
                reply["ticket_sha256"] = "changed"
                self.assertEqual("unavailable", obj.advise(self.s, self.options)["kind"])

    def test_malformed_choices(self):
        base = wire(self.ticket)
        choice = base["answers"][1]
        rows = choice["probabilities"]
        bad_answers = [[], [choice], [*base["answers"], choice],
                       [base["answers"][0], dict(choice, name="wrong")],
                       [dict(base["answers"][0], probability=-1), choice],
                       [dict(name="first_probe", type="refusal")]]
        for changes in (dict(choice="execute"), dict(type="score"), dict(probabilities=rows[:2]),
                        dict(probabilities=rows + [rows[0]]),
                        dict(probabilities=[rows[0], rows[0], rows[2]]),
                        dict(probabilities=[dict(rows[0], value="alien"), *rows[1:]]),
                        *(dict(confidence=v) for v in (True, 1.01, -1, None)),
                        *(dict(probabilities=[dict(rows[0], probability=v), *rows[1:]])
                          for v in (True, 0, -.2, 2, float("nan"), float("inf")))):
            bad_answers.append([base["answers"][0], dict(choice, **changes)])
        for answers in bad_answers:
            result = project(self.ticket, 200, {}, json.dumps(dict(base, answers=answers)))
            self.assertFalse(result["format_valid"])
            self.assertIsNone(result["item"])
        raw = canonical(base)
        for bad in (raw[:-1], "", "[]", '{"model":"gpt-6-luna",' + raw[1:],
                    raw.replace("0.9", "1e999"), canonical(dict(base, refusal="declined")),
                    canonical(dict(base, model="alternate"))):
            self.assertFalse(project(self.ticket, 200, {}, bad)["format_valid"])

    def test_astra_strict_output(self):
        ticket, _ = prepare("astra", self.s, self.options)
        r = wire(ticket)
        for response in (dict(r, output=[]), dict(r, output=r["output"] * 2), dict(r, status="incomplete"),
                         dict(r, model=MODELS["decisions"]), dict(r, output=[dict(type="function_call")])):
            self.assertFalse(project(ticket, 200, {}, canonical(response))["format_valid"])
        for content in (dict(type="refusal"), dict(type="output_text", text='{"ok":1,"ok":2}'),
                        dict(type="output_text", text="{}")):
            r["output"][-1]["content"] = [content]
            self.assertFalse(project(ticket, 200, {}, canonical(r))["format_valid"])

    def test_declined_confidence_and_changed_snapshot(self):
        record, selected, _ = advice(self.frame, "decisions", lambda _: fixture(
            self.ticket, key=next(k for k, v in self.names.items() if v == 0), confidence=.1))
        self.assertEqual((1, "low_confidence"), sandbox_choice(self.frame, self.frame, record, selected, .5))
        current = plan("IV", dict(self.row["visible"], allowed=False), [], self.s.nonce, 0)
        self.assertEqual((None, "state_changed"), sandbox_choice(self.frame, current, record, selected, 0))
        measure = Mock(side_effect=AssertionError("not allowed"))
        with self.assertRaisesRegex(ValueError, "forbidden_execution"):
            execute(current, self.row["visible"], selected, measure)
        measure.assert_not_called()


class PathTests(unittest.TestCase):
    def setUp(self):
        self.config = Study("IV", "dev", "synthetic")
        self.row = world()
        self.initial = deepcopy(self.row)

    def test_off_shadow_replay_sandbox_and_outage(self):
        for provider in MODELS:
            answers = {}
            for label, ticket in requests(self.config, [self.row], None, provider, Counter()):
                _, _, frame, _ = next(native_path(self.config, self.row, None))
                aliases = prepare(provider, frame.snapshot, frame.candidates, ticket["reverse"])[1]
                target = next(k for k, v in aliases.items() if v == 0)
                answers[digest(ticket)] = fixture(ticket, key=target)
            self.assertEqual(2, len(answers))
            with patch.object(Adviser, "advise", side_effect=AssertionError("off must not call")):
                off = run(self.config, [self.row], provider=provider, receipt=answers.get)
            self.assertEqual(1, off["counts"]["native_proved"])
            for mode in ("shadow", "replay", "sandbox"):
                result = run(self.config, [self.row], provider=provider, receipt=answers.get, mode=mode)
                self.assertEqual(off["native_sha256"], result["native_sha256"])
                self.assertEqual(1, result["counts"]["planner_spoiled"])
                self.assertEqual(0, result["order_changes"])
                self.assertAlmostEqual(1.46, result["brier"])
                if mode == "sandbox":
                    self.assertEqual(0, result["counts"]["sandbox_proved"])
                    self.assertNotEqual(off["native_sha256"], result["sandbox_sha256"])
                self.assertEqual(self.row, self.initial)
            for lookup in (None, {}.get, Mock(side_effect=OSError)):
                fallback = run(self.config, [self.row], mode="sandbox", provider=provider, receipt=lookup)
                self.assertEqual(off["native_sha256"], fallback["sandbox_sha256"])
                self.assertIsNone(fallback["correctness"])

    def test_hidden_route_cannot_change_packet(self):
        left = list(requests(self.config, [world()], None, "decisions", Counter()))
        right = list(requests(self.config, [world(False)], None, "decisions", Counter()))
        self.assertEqual(left, right)

    def test_nonfresh_never_action(self):
        for status in ("delta", "stale", "foreign", "forbidden", "empty"):
            self.row["private"]["responses"][1] = dict(status=status, reserve=3)
            outcome = run(self.config, [self.row])
            self.assertEqual(0, outcome["counts"]["native_proved"])
            self.assertEqual(1, outcome["counts"]["native_cost"])

    def test_channel_timeout_no_inference(self):
        h = dict(group="g", source="s", condition="a", version="v", channel=1)
        v = dict(h, invert=0, target="translation", revision="r", object="new", prices=[1, 2], allowed=True)
        row = dict(project="p", case="c", visible=dict(history=[h], steps=[v, dict(v, object="newer")]),
                   private=dict(responses=[["empty", "timeout"], ["fresh", "empty"]]))
        first, second = native_path(Study("I", "dev", "timed"), row, None)
        self.assertIsNone(first[3]["decision"])
        self.assertEqual(3, first[3]["cost"])
        self.assertEqual(-1, second[2].candidates[1].fields[-1])
        self.assertEqual(0, second[3]["decision"])

    def test_select_threshold_only_on_check(self):
        for split in ("dev", "final"):
            with self.assertRaisesRegex(ValueError, "check_only"):
                run(Study("IV", split, "trial"), [self.row], mode="replay", select_threshold=True)
        metrics = Metrics()
        metrics.cutoffs.update([.1, .2, .8])
        metrics.gains.update({.1: -1, .2: 0, .8: 1})
        self.assertEqual(dict(gain=1, accepted=2, threshold=.2), metrics.select_threshold())
        metrics.gains[.8] = -1
        self.assertIsNone(metrics.select_threshold()["threshold"])

    def test_trusted_sum_against_one_fault(self):
        v = dict(parts=["a", "b"], goal=dict(initial=0, order=["a", "b"]), fault_limit=1, budget=1,
                 history=[dict(origin=origin, part=part, bit=bit, active=active)
                          for origin, part, bit, active in (("x", "a", 1, True), ("x", "a", 1, True),
                                                            ("y", "a", 1, True), ("z", "b", 0, True),
                                                            ("old", "b", 1, False))],
                 probes=[dict(id="ab", kind="trusted", parts=["a"], origin="new", cost=1),
                         dict(id="bb", kind="trusted", parts=["b"], origin="new2", cost=2)])
        frame = plan("II", v, [], "identity", 0)
        self.assertEqual(1, frame.native)
        self.assertEqual(0, execute(frame, v, 1, lambda _: 1)["decision"])
        self.assertIsNone(execute(frame, v, 0, lambda _: 1)["decision"])
        v["probes"][1]["kind"] = "repeat"
        updated = plan("II", v, [], "identity", 0)
        self.assertEqual("insufficient_options", eligible(updated.snapshot, updated.candidates)[1])
