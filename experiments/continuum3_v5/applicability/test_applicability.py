"""Открытые контроли прав, смены сигнала, перезапуска и первичного расчёта."""

from collections import Counter
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import gzip
import json
import unittest

from .policy import ARMS, Policy
from .prefix import Full, Sql, append
from .protocol import assign, canonical, index
from .run import run, run_step, trajectory
from .score import FACTORS, audit, project_value, score, select, sensitivity


def fixture():
    links = [dict(source=f"s{i}", group="a" if i < 3 else "b", version="v1", condition="lab")
             for i in range(4)]
    history = [dict(link, object=f"h{i}", channel=1, cost=1) for i, link in enumerate(links)]
    steps = [dict(link, target=f"t{i}", invert=0, object=f"m{i}", revision="r1",
                  prices=[1, 1], allowed=True) for i, link in enumerate(links)]
    return history, steps


class OpenTests(unittest.TestCase):
    def setUp(self):
        self.paid, self.steps = fixture()

    def test_equal_observable_prefix(self):
        for arm in ARMS:
            versions = []
            for truth in ([0, 1, 1, 1], [0, 0, 0, 0]):
                answers = [["empty" if k != bit else "fresh" for k in (0, 1)] for bit in truth]
                versions.append(trajectory(arm, self.paid, self.steps, answers)["trace"])
            left, right = versions
            self.assertEqual(left[0], right[0])
            self.assertEqual(left[1][:6], right[1][:6])
            expected = {"ALWAYS": (5, 8), "NEVER": (7, 4), "PAUSE1": (8, 5)}
            if arm in expected:
                self.assertEqual(tuple(sum(row[8] for row in trace) for trace in versions), expected[arm])

    def test_pause_needs_different_sources(self):
        state = Policy("PAUSE2", self.paid)
        for obj in ("x", "y"):
            state.observe(dict(self.steps[0], object=obj), 0)
        self.assertEqual(state.decide(self.steps[2])[3], "active")
        state.observe(self.steps[1], 0)
        self.assertEqual(state.decide(self.steps[2])[3], "paused")

    def test_group_not_single_or_repeated(self):
        for arm in ("LINK", "NO_GROUP"):
            state = Policy(arm, self.paid)
            state.observe(self.steps[0], 0)
            state.observe(dict(self.steps[0], object="new"), 0)
            self.assertEqual(state.decide(self.steps[2])[0], 1)
            state.observe(self.steps[1], 0)
            self.assertEqual(state.decide(self.steps[2])[0], int(arm == "NO_GROUP"))
            self.assertEqual(state.decide(self.steps[3])[0], 1)

    def test_multi_group_signal(self):
        state = Policy("LINK", self.paid)
        state.observe(self.steps[0], 0)
        state.observe(self.steps[3], 0)
        self.assertEqual(state.decide(self.steps[2])[:4], (0, 1, 0.8, "global"))

    def test_local_loss_and_recovery(self):
        state = Policy("LINK", self.paid)
        step = self.steps[0]
        self.assertEqual(state.decide(step)[2], 0.1)
        self.assertEqual(state.observe(step, 0), "break")
        next_step = dict(step, object="x")
        self.assertEqual(state.decide(next_step)[2], 0.9)
        self.assertEqual(state.observe(next_step, 1), "recover")
        self.assertEqual(state.decide(dict(step, object="y"))[2], 0.1)

    def test_no_alias_or_cross_link_learning(self):
        state = Policy("LINK", self.paid)
        step = self.steps[0]
        state.observe(step, 0)
        for key in ("source", "condition", "version", "group", "target", "revision", "invert"):
            changed = dict(step, **{key: 1 if key == "invert" else "new"})
            decision = state.decide(changed)
            self.assertEqual(decision[5], int(key == "group"))  # группа не меняет саму связь
            self.assertEqual(decision[1] is None, key in ("source", "condition", "version", "group"))

    def test_timeout_and_price_do_not_change_belief(self):
        state = Policy("SMOOTH", self.paid)
        step = self.steps[0]
        before = state.decide(step)
        expensive = dict(step, prices=[1, 2])
        self.assertEqual((before[0], state.decide(expensive)[0]), (1, 0))
        result = run_step(state, expensive, ["empty", "timeout"].__getitem__, sha256())
        self.assertEqual(result[7:11], (None, 3, 3, "no-proof"))
        self.assertEqual(state.decide(step), before)

    def test_proof_or_no_action(self):
        state = Policy("ALWAYS", self.paid)
        step = self.steps[0]
        def forbidden(probe):
            self.fail(f"unexpected call {probe}")
        result = run_step(state, dict(step, allowed=False), forbidden, sha256())
        self.assertEqual(result[6:10], ([], None, 0, 0))
        result = run_step(state, step, ["fresh", "empty"].__getitem__, sha256())
        self.assertEqual(result[6:10], (["empty", "fresh"], 0, 2, 2))
        result = run_step(state, step, ["empty", "fresh"].__getitem__, sha256())
        self.assertEqual(result[6:10], (["fresh"], 1, 1, 1))

    def test_history_ablation(self):
        steps = self.steps + [dict(s, object=s["object"] + "x") for s in self.steps]
        answers = [["empty", "fresh"]] * len(steps)
        self.assertEqual(trajectory("LINK", [], steps, answers),
                         trajectory("LOCAL_LAST", self.paid, steps, answers))

    def test_removal_survives_restart(self):
        for journal in (Full, Sql):
            with TemporaryDirectory() as tmp:
                path = Path(tmp) / "prefix"
                with journal(path) as book:
                    append(book, [dict(op="put", id=h["object"], key=h["object"], payload=h,
                                       scope="test", source=h["source"], version="v1",
                                       source_version=h["version"], conditions=h["condition"])
                                  for h in self.paid])
                with journal(path) as book:
                    book.apply(dict(op="withdraw", id="w1", target="h0", reason="expired"))
                with journal(path) as cold:
                    paid = [r["event"]["payload"] for r in cold.query({"op": "facts"})["rows"]]
                state = Policy("LINK", paid)
                self.assertEqual(state.decide(self.steps[0])[3], "cold")
                self.assertEqual(state.decide(self.steps[1])[3], "prior")


class AccountingTests(unittest.TestCase):
    def test_quality_before_price_and_exact_tie(self):
        ok = Counter(n=10, proof=10)
        values = {"LAST": (2, ok), "ALWAYS": (2, ok), "NEVER": (1, Counter(n=10, proof=0)),
                  "SQL": (1, ok)}
        self.assertEqual(select(values), "ALWAYS")

    def test_equal_weight_and_missing_bounds(self):
        cases = {}
        for mode, freq, price in FACTORS:
            n = 2 if freq else 1
            cases[mode, freq, price] = {"LINK": Counter(n=n, proof=n - 1, penalty=n+1,
                                                       no_proof=1, potential_saving=1)}
        value, counts = project_value(cases, "LINK")
        self.assertEqual((value, counts["n"]), (Fraction(7, 4), 36))
        bounds = sensitivity(cases, "LINK", False, "a", counts, value)
        self.assertEqual((bounds["a_lo"], bounds["a_hi"], bounds["a_completion"]), (1, 1.75, .25))
        guard, counts = project_value(cases, "LINK", guard=True)
        self.assertEqual((guard, counts["n"]), (Fraction(1, 4), 6))

    def test_open_pipeline_and_mutations(self):
        from ..worlds import generate

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            worlds, out = root / "dev.jsonl", root / "run"
            worlds.write_bytes(b"".join(canonical(w) + b"\n" for w in generate("I", "dev", 51225, 1)))
            assign(worlds, out, "dev")
            run(worlds, out)
            result = score(worlds, out, root / "tables")
            self.assertEqual(result["allowed"], result["proof"])
            _, offsets = index(worlds, out)
            raw = root / "mutant.gz"
            with gzip.open(out / "raw.jsonl.gz", "rb") as source:
                lines = source.readlines()
            def replay(records):
                with gzip.open(raw, "wb") as target:
                    target.writelines(records)
                return len(list(audit(worlds, out, offsets, raw)))
            self.assertEqual(replay(reversed(lines)), 27)
            changed = json.loads(lines[0])
            changed["runs"]["ALWAYS"]["trace"][1][0] = 9
            for records in (lines[1:], lines + lines[:1], [canonical(changed)+b"\n"] + lines[1:]):
                with self.assertRaises(ValueError):
                    replay(records)
            worlds.write_bytes(worlds.read_bytes() + b"\n")
            with self.assertRaises(ValueError):
                index(worlds, out)


if __name__ == "__main__":
    unittest.main()
