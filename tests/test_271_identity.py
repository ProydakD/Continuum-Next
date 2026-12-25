"""Локальная идентичность методов не выводится через промежуточный опыт."""
import unittest

from continuum_next.planning import recommend
from test_270_planning import TARGET, choose, measurement, packet, plan, policy, withdraw


OBJECTIVES = ("score", "one_probe", "note_rank")
CONFLICT = "conflicting_observations"


def same_labels():
    return [plan("a", text="Scan"), plan("b", text="Scan", hypotheses=["b", "c", "a"]),
            plan("c", text="Scan")]


def repeats(answer):
    return [row["id"] for row in answer["skipped"] if "already_attempted" in row["reasons"]]


def partial_policy():
    mapping = policy()
    del mapping["bindings"][1]  # read-b без явного метода между read-a и read-c.
    return mapping


class MethodIdentity(unittest.TestCase):
    def test_equal_text_distinct_methods_and_legacy_comparison(self):
        current = packet("now", measurement("a", "1", status="failed"), designs=same_labels())
        for objective in OBJECTIVES:
            with self.subTest(objective=objective):
                legacy = recommend(current, **TARGET, objective=objective)
                self.assertEqual(repeats(legacy), ["read-a", "read-b", "read-c"])
                if objective != "note_rank":
                    self.assertFalse({"reason", "snapshot", "observations", "verified"}.intersection(legacy))
                result = choose(current, objective=objective, compare_history=True)
                self.assertEqual(repeats(result), ["read-a"])
                self.assertEqual([r["id"] for r in result["ranked"]], ["read-b", "read-c"])
                self.assertEqual(result["history_effect"], dict(
                    without_attempts="read-a", choice_changed=True, excluded_by_attempts=[],
                    skipped_as_repeat=["read-a"]))

    def test_already_attempted_does_not_hide_unmeasured_direct_target(self):
        designs = same_labels()
        designs[1]["text"] = "Read B"
        negative = [measurement("a", "1", hit=False), measurement("b", "2", hit=False)]
        current = packet("now", *negative, designs=designs)
        confirmed = packet("now", *negative, measurement("c", "3"), designs=designs)
        aliases = policy()
        aliases["bindings"][2]["method"] = "method-a"
        for objective in OBJECTIVES:
            with self.subTest(objective=objective):
                options = dict(objective=objective, direct_confirmation=True, compare_history=True)
                result = choose(current, **options)
                self.assertEqual((result["reason"], result["recommended"], result.get("required_outcome")),
                                 ("direct_observation_required", "read-c", "x"))
                self.assertEqual(result["history_effect"]["excluded_by_attempts"], ["a", "b"])
                self.assertEqual(result["history_effect"]["skipped_as_repeat"], ["read-a", "read-b"])
                self.assertEqual(sum(r["used"] for r in result["observations"]), 2)
                self.assertFalse(result["verified"])
                self.assertEqual(choose(current, policy=aliases, **options)["reason"], "already_attempted")
                self.assertEqual(choose(confirmed, **options)["reason"], "already_confirmed")
                legacy = recommend(confirmed, **TARGET, objective=objective)
                self.assertIn(CONFLICT, [w["reason"] for w in legacy["warnings"]])
                self.assertEqual(legacy["excluded_hypotheses"], ["b"])

    def test_aliases_compare_outcomes_only_within_the_same_hypothesis_set(self):
        aliases = policy()
        aliases["bindings"][1]["method"] = "method-a"
        permuted = plan("b", hypotheses=["b", "a", "c"])
        first = measurement("a", "1", hit=False)
        second = measurement("b", "2", hit=False)
        current = packet("now", first, second, designs=[plan("a"), permuted, plan("c")])
        result = choose(current, policy=aliases)
        self.assertEqual(result["reason"], CONFLICT)
        self.assertIsNone(result["recommended"])
        self.assertEqual(result["excluded_hypotheses"], [])
        self.assertEqual([r["reasons"] for r in result["attempts"]], [[CONFLICT], [CONFLICT]])
        self.assertFalse(any(r["used"] for r in result["observations"]))

    def test_aliases_block_repeats_even_across_incomparable_hypotheses(self):
        aliases = policy()
        aliases["bindings"][1]["method"] = "method-a"
        first = measurement("a", "1", hit=False)
        second = measurement("b", "2", hit=False)
        smaller = plan("b", hypotheses=["b", "c"], outcomes=[
            dict(id="x", excludes=["c"]), dict(id="y", excludes=["b"])])
        designs = [plan("a"), smaller, plan("c")]
        only_first = packet("now", first, designs=designs)
        self.assertEqual(repeats(choose(only_first, policy=aliases)), ["read-a", "read-b"])
        second[-1]["hypotheses"] = ["c", "b"]
        both = choose(packet("now", first, second, designs=designs), policy=aliases)
        self.assertEqual(both["excluded_hypotheses"], ["a", "b"])
        self.assertEqual([r["reason"] for r in both["observations"]], ["counted", "counted"])

    def test_partial_map_is_pairwise_not_a_transitive_union(self):
        for attempted, blocked in (("a", ["read-a", "read-b"]), ("b", ["read-a", "read-b", "read-c"]),
                                   ("c", ["read-b", "read-c"])):
            with self.subTest(attempted=attempted):
                current = packet("now", measurement(attempted, "1", status="inconclusive"), designs=same_labels())
                result = choose(current, policy=partial_policy(), compare_history=True)
                self.assertEqual(repeats(result), blocked)
                self.assertEqual(result["history_effect"]["skipped_as_repeat"], blocked)

    def test_ambiguous_intermediate_observation_cannot_merge_explicit_methods(self):
        # A и непривязанный B исключают a. C исключает c. Спорная пара B/C не включает A.
        designs = same_labels()
        designs[1]["outcomes"] = plan("a")["outcomes"]
        middle = measurement("a", "2", hit=False)
        middle[-1]["experiment"] = "read-b"
        current = packet("now", measurement("a", "1", hit=False), middle, measurement("c", "3", hit=False),
                         designs=designs)
        result = choose(current, policy=partial_policy())
        self.assertEqual(result["reason"], CONFLICT)
        self.assertEqual(result["excluded_hypotheses"], ["a"])
        self.assertEqual([a["reasons"] for a in result["attempts"]], [[], [CONFLICT], [CONFLICT]])
        self.assertEqual([r["used"] for r in result["observations"]], [True, False, False])

    def test_retry_releases_only_requested_failure_not_a_separate_blocker(self):
        first = measurement("a", "1", status="failed")
        second = measurement("b", "2", status="failed")
        current = packet("now", first, second, designs=same_labels())
        retry = dict(retry_failed=["try-1"], compare_history=True)
        result = choose(current, **retry)
        self.assertEqual(result["recommended"], "read-a")
        self.assertEqual(result["history_effect"]["skipped_as_repeat"], ["read-b"])
        self.assertTrue(result["attempts"][0]["retry_requested"])
        self.assertNotIn("retry_requested", result["attempts"][1])
        self.assertEqual(repeats(choose(current, policy=partial_policy(), **retry)),
                         ["read-a", "read-b", "read-c"])
        aliases = policy()
        aliases["bindings"][1]["method"] = "method-a"
        self.assertEqual(repeats(choose(current, policy=aliases, **retry)), ["read-a", "read-b"])
        self.assertEqual(repeats(choose(current, policy=aliases, retry_failed=["try-1", "try-2"])), [])
        for invalid in (["try-1", "try-1"], ["read-a"], ["unknown"]):
            with self.assertRaisesRegex(ValueError, "retry_failed"):
                choose(current, retry_failed=invalid)
        with self.assertRaisesRegex(ValueError, "retry_failed"):
            choose(packet("now", first, [withdraw("try-1")]), **retry)

    def test_unplanned_attempt_uses_its_own_text_and_hypotheses(self):
        row, = measurement("a", "1", status="failed")
        del row["experiment"]
        row["text"] = "Scan"
        current = packet("now", [row], designs=same_labels())
        self.assertEqual(repeats(choose(current)), ["read-a", "read-b", "read-c"])
        self.assertEqual(repeats(choose(current, retry_failed=["try-1"])), [])
        row["hypotheses"] = ["a", "b"]
        self.assertEqual(repeats(choose(packet("now", [row], designs=same_labels()))), [])

    def test_shared_local_ids_and_text_do_not_create_cross_task_methods(self):
        current = packet(designs=same_labels())
        past = packet("past", measurement("a", "1"), designs=same_labels())
        mapping = policy("past")
        del mapping["bindings"][3]  # Не привязали read-a в старой задаче.
        result = choose(current, past, policy=mapping, compare_history=True)
        self.assertEqual(result["observations"][0]["reason"], "unbound_method")
        self.assertTrue(all(r["sources"] == 0 for r in result["ranked"]))
        self.assertEqual(repeats(result), [])
        with self.assertRaisesRegex(ValueError, "snapshot"):
            choose(current, past, compare_history=True, snapshot=result["snapshot"])

    def test_unmapped_extended_calls_keep_pre_filter_conflicts(self):
        # Старая форма без карты: обязательность evidence для голоса не должна
        # менять порядок диагностики несовместимых локальных попыток.
        current = packet("now", measurement("c", "one"),
                         measurement("c", "two", hit=False, evidence=False))
        for objective in OBJECTIVES:
            for direct in (True, False):
                for compare in (True, False):
                    with self.subTest(objective=objective, direct=direct, compare=compare):
                        view = recommend(current, **TARGET, objective=objective,
                                         direct_confirmation=direct, compare_history=compare)
                        self.assertEqual(view["remaining_hypotheses"], ["a", "b", "c"])
                        self.assertEqual([r["reasons"] for r in view["attempts"]], [[CONFLICT], [CONFLICT]])
                        if direct or objective == "note_rank":
                            self.assertIsNone(view["recommended"])
                            self.assertEqual(view["reason"], CONFLICT)
