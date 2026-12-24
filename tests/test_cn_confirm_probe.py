"""Регрессия: различение гипотез не равно получению положительного свидетельства."""
import copy
from dataclasses import replace
import unittest

from experiments.cn_confirm_probe import advise_with_proof, choose
from experiments.cn_experience import trial
from experiments.cn_experience.history import history


class Confirmation(unittest.TestCase):
    def setUp(self):
        self.task = next(history("dev-confirm-case")).task
        self.prior = [self.task.report("a", "cache", "miss"), self.task.report("b", "queue", "miss")]
        self.packet = trial.packet(self.task, self.prior)
        self.options = dict(version=self.task.version, conditions=self.task.conditions,
                            history=self.prior, scope=self.task.scope, certificates={("disk", "hit"): "disk"})

    def test_selects_an_untried_direct_measurement_not_a_result(self):
        before = copy.deepcopy(self.packet)
        self.assertEqual(trial.read(self.task, self.prior, "experience")[2], [])
        decision = advise_with_proof(self.packet, **self.options)
        self.assertEqual(self.packet, before)
        self.assertEqual(decision["recommended"], "disk")
        self.assertEqual(decision["action"], "probe")
        self.assertEqual(decision["confirmation"], {"hypothesis": "disk", "outcome": "hit", "verified": False})
        self.assertEqual(choose(self.task, self.prior, "confirm", trial)[0][2], ["disk"])

    def test_never_infers_certificate_from_the_remaining_name(self):
        for mapping in ({}, {("disk", "miss"): "disk"}, {("disk", "hit"): "queue"}):
            result = advise_with_proof(self.packet, **dict(self.options, certificates=mapping))
            self.assertIsNone(result["recommended"])
        plan = next(p for p in self.packet["experiments"] if p["id"] == "disk")
        plan["outcomes"][0]["excludes"] = ["queue"]
        self.assertIsNone(advise_with_proof(self.packet, **self.options)["recommended"])

    def test_no_retry_of_a_failed_or_revoked_measurement(self):
        failed = self.prior + [self.task.report("c", "disk", "failed")]
        self.assertFalse(choose(self.task, failed, "confirm", trial)[1])
        revoked = self.prior + [self.task.report("d", "disk", "revoke")]
        self.assertIsNone(advise_with_proof(self.packet, **dict(self.options, history=revoked))["recommended"])
        expired = trial.packet(self.task, self.prior)
        next(e for e in expired["experiments"] if e["id"] == "disk")["withdrawal"] = {"reason": "retired"}
        self.assertIsNone(advise_with_proof(expired, **self.options)["recommended"])

    def test_review_and_scope_are_not_overridden(self):
        result = advise_with_proof(self.packet, recheck_plan={"strict": False}, **self.options)
        self.assertEqual(result["action"], "review")
        self.assertIsNone(result["recommended"])
        self.assertFalse(choose(replace(self.task, epoch=2), self.prior, "confirm", trial)[1])
        self.assertFalse(choose(replace(self.task, conditions="other"), self.prior, "confirm", trial)[1])
        self.assertFalse(choose(self.task, self.prior, "note", trial)[1])
        withdrawal = self.prior + [self.task.report("e", "disk", "withdrawn")]
        self.assertEqual(choose(self.task, withdrawal, "confirm", trial)[0][0], "refuse:withdrawn")

    def test_bad_history_and_incomplete_context_require_review(self):
        unsafe = dict(self.packet, profile_issue="delivery_profile_changed")
        self.assertIsNone(advise_with_proof(unsafe, **self.options)["recommended"])
        conflict = self.prior + [self.task.report("s1", "disk", "hit"), self.task.report("s2", "disk", "miss")]
        result = advise_with_proof(self.packet, **dict(self.options, history=conflict))
        self.assertIsNone(result["recommended"])
        for flag in (dict(truncated=True), dict(next_page="cursor"), dict(next_offset=1),
                     dict(totals={"experiments": 4})):
            with self.subTest(flag), self.assertRaises(ValueError):
                advise_with_proof(dict(self.packet, **flag), **self.options)
