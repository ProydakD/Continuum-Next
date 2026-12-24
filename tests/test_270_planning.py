from copy import deepcopy
from hashlib import sha256
import unittest

from continuum_next.ledger import Ledger, canonical
from continuum_next.planning import policy_task_ids, recommend


TARGET = dict(version="build:2", conditions="bench")
HYPOTHESES = ["a", "b", "c"]
PRIVATE = "закрытое описание"


def plan(target, **changes):
    row = dict(kind="experiment", id="read-" + target, text=PRIVATE + target, risk=1, seconds=4, cost=2,
               hypotheses=HYPOTHESES, outcomes=[
                   dict(id="x", excludes=[h for h in HYPOTHESES if h != target]),
                   dict(id="y", excludes=[target])], **TARGET)
    return row | changes


def measurement(target, key, *, hit=True, source=None, status="observed", evidence=True, **changes):
    source = source or PRIVATE + key
    attempt = dict(kind="attempt", id="try-" + key, text=PRIVATE, result=PRIVATE, retry_when=PRIVATE,
                   seconds=1, cost=1, hypotheses=HYPOTHESES, experiment="read-" + target,
                   source=source, status=status, **TARGET)
    if status != "observed":
        return [attempt]
    attempt["outcome"] = "x" if hit else "y"
    if not evidence:
        return [attempt]
    obs = dict(kind="evidence", id="obs-" + key, claim=target, stance="supports" if hit else "contradicts",
               text=PRIVATE, source=source, version="instrument:1", conditions=TARGET["conditions"],
               project_version=TARGET["version"])
    attempt["evidence_id"] = obs["id"]
    return [obs | changes, attempt]


def withdraw(key):
    return dict(kind="withdraw", target=key, reason=PRIVATE)


def packet(key="now", *events, designs=None, scope="records"):
    ledger = Ledger()
    claims = [dict(kind="claim", id=h, text=PRIVATE, scope=scope) for h in HYPOTHESES]
    ledger.publish(claims + (designs or [plan(h) for h in HYPOTHESES]), "researcher", 2)
    for i, group in enumerate(events, 3):
        ledger.publish(group, "researcher", i)
    task = dict(id=key, workspace="lab", revision=len(events) + 2, head=sha256(canonical(events).encode()).hexdigest(),
                version=TARGET["version"])
    return ledger.packet(task)


def binding(key, target):
    return dict(task_id=key, experiment="read-" + target, method="method-" + target, hit=["x"], miss=["y"])


def policy(*tasks):
    return dict(workspace="lab", task_id="now", scope="records", **TARGET,
                bindings=[binding(key, h) for key in ("now", *tasks) for h in HYPOTHESES],
                confirmations=[dict(experiment="read-" + h, hypothesis=h, outcome="x") for h in HYPOTHESES])


def choose(current, *history, objective="note_rank", **options):
    options.setdefault("policy", policy(*(p["task"]["id"] for p in history)))
    return recommend(current, **TARGET, history=list(history), objective=objective, **options)


class MethodHistory(unittest.TestCase):
    def test_exact_posterior_by_source_not_by_record_and_no_double_count(self):
        a = packet("one", measurement("a", "1"), measurement("a", "2"))
        miss = packet("two", measurement("a", "3", hit=False))
        b = packet("three", *(measurement("b", str(n), source="same") for n in range(5)))
        current = packet()
        before = canonical([current, a, miss, b])
        result = choose(current, a, miss, b, compare_history=True)
        self.assertEqual([("read-b", "2/3"), ("read-a", "3/5"), ("read-c", "1/2")],
                         [(r["id"], r["estimate"]) for r in result["ranked"]])
        self.assertEqual(result["tie_breaker"], "score")
        self.assertEqual(result["recommended"], "read-b")
        self.assertEqual(result["history_effect"]["without_attempts"], "read-a")
        self.assertTrue(result["history_effect"]["choice_changed"])
        self.assertEqual(sum(r["used"] for r in result["observations"]), 4)
        self.assertEqual([r["reason"] for r in result["observations"][-5:]], ["duplicate_source"] * 4 + ["counted"])
        self.assertEqual(choose(current, a, miss, b, objective="score")["recommended"], "read-a")
        self.assertEqual(before, canonical([current, a, miss, b]))
        self.assertNotIn(PRIVATE, canonical(result))

    def test_without_policy_uses_cost_time_and_publication_order_not_risk_or_id(self):
        for changes, expected, tie in (({}, "read-b", "order"), (dict(seconds=2), "read-a", "seconds"),
                                       (dict(seconds=1, cost=5), "read-b", "cost")):
            current = packet(designs=[plan("b", risk=5), plan("a", **changes)])
            result = recommend(current, objective="note_rank", **TARGET)
            self.assertEqual((result["recommended"], result["tie_breaker"]), (expected, tie))
            self.assertTrue(all(r["estimate"] == "1/2" for r in result["ranked"]))
            self.assertFalse(result["verified"])
            self.assertNotIn("history_effect", result)

    def test_only_exact_policy_equivalence_and_scope_allow_transfer(self):
        other = packet("past", measurement("b", "1"))
        unlinked = policy("past")
        unlinked["bindings"][-2]["method"] = "unrelated"
        for history, mapping, why in ((other, unlinked, "unbound_method"),
                                      (packet("past", measurement("b", "1"), scope="other"),
                                       policy("past"), "scope_mismatch")):
            result = choose(packet(), history, policy=mapping)
            self.assertEqual(result["recommended"], "read-a")
            self.assertEqual(result["observations"][0]["reason"], why)
        self.assertEqual(choose(packet(), other)["recommended"], "read-b")
        no_match = choose(packet(scope="elsewhere"), other)
        self.assertIsNone(no_match["recommended"])
        self.assertTrue(all("scope_mismatch" in r["reasons"] for r in no_match["skipped"]))

    def test_a_failure_is_not_a_negative_measurement(self):
        other = packet("past", measurement("b", "1", status="failed"),
                       measurement("b", "2", status="inconclusive"), measurement("b", "3", hit=False))
        result = choose(packet(), other)
        self.assertEqual([r["reason"] for r in result["observations"]], ["failed", "inconclusive", "counted"])
        self.assertEqual(result["ranked"][-1]["estimate"], "1/3")
        self.assertEqual(result["ranked"][-1]["id"], "read-b")
        partial = policy("past")
        partial["bindings"][-2]["miss"] = []
        cold = choose(packet(), other, policy=partial)
        self.assertEqual(cold["observations"][-1]["reason"], "unclassified_outcome")
        self.assertTrue(all(r["sources"] == 0 for r in cold["ranked"]))

    def test_conflict_requires_review_within_and_across_tasks_withdrawal_precedes_count(self):
        first = measurement("b", "1", source="same")
        second = measurement("b", "2", source="same", hit=False)
        for history, reason in (((packet("one", first, second),), "conflicting_evidence"),
                                ((packet("one", first), packet("two", second)), "source_conflict")):
            result = choose(packet(), *history)
            self.assertIsNone(result["recommended"])
            self.assertEqual(result["reason"], reason)
            self.assertFalse(any(r["used"] for r in result["observations"]))
        result = choose(packet(), packet("one", first), packet("two", second, [withdraw("try-2")]))
        self.assertEqual(result["recommended"], "read-b")
        self.assertEqual(result["observations"][-1]["reason"], "attempt_withdrawn")
        self.assertNotIn(PRIVATE, canonical(result))

    def test_only_signed_compatible_linked_observations_vote(self):
        hit = measurement("b", "1")
        unknown = deepcopy(hit)
        unknown[0].pop("version")
        for entries, why in (
            ((measurement("b", "1", evidence=False),), "missing_evidence"),
            ((measurement("b", "1", project_version="other"),), "version_different"),
            ((measurement("b", "1", stance="contradicts"),), "stance_mismatch"),
            ((unknown,), "source_identity_unknown"),
            ((hit, [withdraw("obs-1")]), "evidence_withdrawn"),
            ((hit, [withdraw("read-b")]), "experiment_withdrawn"),
            ((hit, [withdraw("a")]), "hypothesis_withdrawn"),
            ((hit, [dict(kind="verification", target="obs-1", verdict="invalidated",
                         conditions="bench", reason=PRIVATE)]), "needs_revalidation"),
        ):
            with self.subTest(why=why):
                result = choose(packet(), packet("past", *entries))
                self.assertEqual(result["observations"][0]["reason"], why)
                self.assertTrue(all(r["sources"] == 0 for r in result["ranked"]))

    def test_version_conditions_and_unavailable_sources_do_not_transfer(self):
        for field in ("version", "conditions"):
            changes = {field: "other"}
            entry = measurement("b", "1")
            entry[1].update(changes)
            entry[0]["project_version" if field == "version" else field] = "other"
            past = packet("past", entry, designs=[plan(h, **changes) for h in HYPOTHESES])
            self.assertEqual(choose(packet(), past)["observations"][0]["reason"], field + "_changed")
        past = packet("past", measurement("b", "1"))
        past["evidence"][0]["watch_issue"] = "unavailable"
        result = choose(packet(), past)
        self.assertEqual(result["observations"][0]["reason"], "needs_revalidation")
        self.assertEqual(result["recommended"], "read-a")

    def test_repeat_alias_and_limits_apply_before_ranking(self):
        past = packet("past", measurement("b", "1"))
        current = packet(designs=[plan("a"), plan("b", risk=3, cost=6, seconds=7), plan("c")])
        for budget in (dict(max_risk=2), dict(max_cost=5), dict(max_seconds=6)):
            result = choose(current, past, **budget)
            self.assertEqual(result["recommended"], "read-a")
            self.assertEqual(result["skipped"], [{"id": "read-b", "reasons": list(budget)}])
        current = packet("now", measurement("a", "failed", status="failed"))
        aliases = policy("past")
        aliases["bindings"][0]["method"] = "method-b"
        result = choose(current, past, policy=aliases, compare_history=True)
        self.assertEqual(result["history_effect"]["skipped_as_repeat"], ["read-a", "read-b"])
        self.assertEqual(result["recommended"], "read-c")


class DirectConfirmation(unittest.TestCase):
    def setUp(self):
        self.negative = [measurement("a", "1", hit=False), measurement("b", "2", hit=False)]
        self.current = packet("now", *self.negative)

    def test_two_negatives_allow_only_an_explicit_advisory_request(self):
        for obj in ("note_rank", "score", "one_probe"):
            ordinary = choose(self.current, objective=obj)
            self.assertEqual(ordinary["remaining_hypotheses"], ["c"])
            self.assertEqual(ordinary["hypothesis_states"]["c"], "proposed")
            self.assertIsNone(ordinary["recommended"])
            direct = choose(self.current, objective=obj, direct_confirmation=True)
            self.assertEqual((direct["reason"], direct["recommended"], direct["target"], direct["required_outcome"]),
                             ("direct_observation_required", "read-c", "c", "x"))
            self.assertFalse(direct["verified"])
            self.assertNotIn("completion", direct)
            self.assertEqual(direct["ranked"][0]["gain"], 0)
            self.assertEqual(direct["hypothesis_states"], ordinary["hypothesis_states"])
            self.assertNotIn(PRIVATE, canonical(direct))

    def test_limits_are_not_bypassed_even_for_nested_comparison_or_explicit_retry(self):
        failed = packet("now", *self.negative, measurement("c", "3", status="failed"))
        for current, options in ((self.current, {}), (failed, dict(retry_failed=["try-3"]))):
            for name in ("max_risk", "max_cost", "max_seconds"):
                result = choose(current, direct_confirmation=True, compare_history=True, **options, **{name: 0})
                self.assertIsNone(result["recommended"])
                self.assertIsNone(result["history_effect"]["without_attempts"])
                self.assertEqual(result["reason"], name)
        self.assertEqual(choose(failed, direct_confirmation=True)["reason"], "already_attempted")
        self.assertEqual(choose(failed, direct_confirmation=True, retry_failed=["try-3"])["recommended"], "read-c")
        self.assertEqual(choose(failed, direct_confirmation=True)["reason"], "already_attempted")
        uncertain = packet("now", *self.negative, measurement("c", "3", status="inconclusive"))
        self.assertEqual(choose(uncertain, direct_confirmation=True)["reason"], "already_attempted")
        with self.assertRaises(ValueError):
            choose(uncertain, direct_confirmation=True, retry_failed=["try-3"])

    def test_confirmation_must_be_unambiguous_positive_and_named(self):
        repeated = policy() | dict(confirmations=policy()["confirmations"] * 2)
        for mapping, reason in ((None, "missing_confirmation"),
                                (policy() | dict(confirmations=[]), "missing_confirmation"),
                                (repeated, "ambiguous_confirmation")):
            result = choose(self.current, policy=mapping, direct_confirmation=True)
            self.assertIsNone(result["recommended"])
            self.assertEqual(result["reason"], reason)
        for change in (dict(experiment="unknown"), dict(outcome="y"), dict(hypothesis="a"), dict(outcome="unknown")):
            invalid = policy()
            invalid["confirmations"][-1].update(change)
            result = choose(self.current, policy=invalid, direct_confirmation=True)
            self.assertEqual(result["reason"], "invalid_confirmation")
            self.assertIsNone(result["recommended"])

    def test_already_confirmed_requires_the_correct_bound_observation_not_just_support(self):
        observed = measurement("c", "3")
        complete = packet("now", *self.negative, observed)
        result = choose(complete, direct_confirmation=True)
        self.assertEqual(result["reason"], "already_confirmed")
        self.assertEqual(result["confirmed_by"], dict(attempt="try-3", evidence_id="obs-3", experiment="read-c"))
        self.assertEqual(result["target"], "c")
        self.assertEqual(result["required_outcome"], "x")
        self.assertIsNone(result["recommended"])
        self.assertFalse(result["verified"])
        for current in (packet("now", *self.negative, observed[:1]),
                        packet("now", *self.negative, observed, [withdraw("try-3")]),
                        packet("now", *self.negative, observed, [withdraw("obs-3")])):
            result = choose(current, direct_confirmation=True)
            self.assertIsNone(result["recommended"])
            self.assertNotIn("confirmed_by", result)
        ambiguous = policy()
        ambiguous["confirmations"].append(ambiguous["confirmations"][-1] | dict(hypothesis="b"))
        conflict = choose(complete, direct_confirmation=True, policy=ambiguous)
        self.assertEqual(conflict["reason"], "ambiguous_confirmation")
        self.assertNotIn("confirmed_by", conflict)

    def test_unrelated_experiment_and_negative_result_from_a_different_scope(self):
        ledger = Ledger()
        rows = [dict(kind="claim", id=h, text=h, scope="records") for h in HYPOTHESES]
        rows.extend(plan(h) for h in HYPOTHESES)
        ledger.publish(rows, "operator", 1)
        for i, group in enumerate(self.negative, 2):
            ledger.publish(group, "operator", i)
        other = ["p", "q"]
        rows = [dict(kind="claim", id=h, text=h, scope="other") for h in other]
        rows.append(plan("p", hypotheses=other, outcomes=[dict(id="x", excludes=["q"]),
                                                         dict(id="y", excludes=["p"])]))
        proof, attempt = measurement("p", "outside", hit=False)
        rows += [proof, attempt | dict(hypotheses=other)]
        ledger.publish(rows, "operator", 4)
        result = choose(ledger.packet(self.current["task"]), direct_confirmation=True)
        self.assertEqual(result["remaining_hypotheses"], ["c"])
        self.assertEqual(result["recommended"], "read-c")
        self.assertEqual(result["observations"][-1]["reason"], "scope_mismatch")
        self.assertIn({"id": "read-p", "reasons": ["scope_mismatch"]}, result["skipped"])

    def test_zero_and_two_remaining_no_direct_bypass(self):
        none = packet("now", *self.negative, measurement("c", "3", hit=False))
        self.assertEqual(choose(none, direct_confirmation=True)["reason"], "no_remaining_hypotheses")
        two = packet("now", self.negative[0])
        self.assertEqual(choose(two, direct_confirmation=True)["reason"], "ranked")
        result = choose(two, direct_confirmation=True, max_cost=0)
        self.assertIsNone(result["recommended"])
        self.assertEqual(result["reason"], "multiple_remaining_hypotheses")

    def test_review_precedes_confirmation(self):
        unlinked = packet("now", self.negative[0], measurement("b", "2", hit=False, evidence=False))
        blocked = deepcopy(self.current)
        blocked["attempts"][0]["watch_issue"] = "unavailable"
        for current in (unlinked, blocked, self.current | {"profile_issue": "delivery_profile_changed"},
                        packet("now", *self.negative, [withdraw("obs-1")]),
                        packet("now", *self.negative, [withdraw("read-c")]),
                        packet("now", *self.negative, measurement("a", "conflict"))):
            decision = choose(current, direct_confirmation=True)
            self.assertIsNone(decision["recommended"])
            self.assertNotIn("confirmed_by", decision)
            self.assertNotEqual(decision["reason"], "direct_observation_required")

    def test_existing_unusable_required_basis_has_priority_over_advice(self):
        dependency = dict(kind="claim", id="clock", text=PRIVATE)
        proof = dict(kind="evidence", id="time", source=PRIVATE, claim="clock", text=PRIVATE,
                     project_version="other", conditions="bench", version="time:1", stance="supports")
        for rows, reason in (([dependency], "direct_observation_required"), ([dependency, proof], "review_sources"),
                             ([dependency, proof | dict(project_version=TARGET["version"])],
                              "direct_observation_required")):
            current = packet("now", *self.negative, rows)
            current["task"]["delivery"] = {"required": ["clock", "c"]}
            result = choose(current, direct_confirmation=True)
            self.assertEqual(result["reason"], reason)
            self.assertFalse(result["verified"])


class PlanningBoundary(unittest.TestCase):
    def test_incomplete_or_inconsistent_history_is_not_an_empty_vote(self):
        for change in (dict(evidence=[]), dict(claims=[]), dict(experiments=[])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                choose(packet(), packet("past", measurement("b", "1")) | change)
        for change in (dict(outcome="unknown"), dict(revision=99), dict(conditions="other")):
            past = packet("past", measurement("b", "1"))
            past["attempts"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                choose(packet(), past)

    def test_rejects_partial_and_mixed_packets(self):
        past = packet("past")
        for change in (dict(truncated=True), dict(next_page="page"), dict(next_offset=2),
                       dict(totals={"experiments": 6}), dict(metadata_omitted=True), dict(evidence=None),
                       dict(task=past["task"] | dict(workspace="other"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                choose(packet(), past | change)
        with self.assertRaises(ValueError):
            choose(packet(), past, policy=policy())
        with self.assertRaises(ValueError):
            choose(packet(), policy=policy("past"))
        with self.assertRaises(ValueError):
            choose(packet(), past, past, policy=policy("past", "other"))
        with self.assertRaises(ValueError):
            choose(packet() | dict(streams=[{}] * 32768))

    def test_validate_map_before_fetch(self):
        options = dict(workspace="lab", task_id="now", **TARGET)
        self.assertEqual(policy_task_ids(policy("two", "one"), **options), ["two", "one"])
        invalid = [dict(workspace="other"), dict(version="v1"), dict(conditions="other"), dict(scope=""),
                   dict(task_id="other"), dict(unknown=0), dict(confirmations=[dict(hypothesis="a")]),
                   dict(bindings=[binding("past", "a")] * 2), dict(bindings=[binding("past", "a") | {"miss": ["x"]}]),
                   dict(bindings=[binding(f"past-{i}", "a") for i in range(129)])]
        for change in invalid:
            with self.subTest(change=change), self.assertRaises(ValueError):
                policy_task_ids(policy() | change, **options)
        with self.assertRaises(ValueError):
            choose(packet(), policy=policy() | dict(bindings=[binding("now", "a") | dict(miss=["absent"])]))
        for bad in (dict(offset=1), dict(offset=True), dict(direct_confirmation=1), dict(max_cost=True)):
            with self.assertRaises(ValueError):
                choose(packet(), **bad)

    def test_page_all_observations_with_pinned_snapshot_and_without_truncating_the_vote(self):
        past = packet("past", *(measurement("b", str(i)) for i in range(105)))
        current = packet()
        first = page = choose(current, past)
        self.assertEqual(first["ranked"][0]["estimate"], "106/107")
        self.assertEqual(first["totals"]["observations"], 105)
        self.assertIsNotNone(first["next_offset"])
        collected = []
        while True:
            self.assertLessEqual(len(canonical(page).encode()), 24576)
            self.assertNotIn(PRIVATE, canonical(page))
            self.assertEqual(page["recommended"], "read-b")
            collected.extend(row["attempt"] for row in page["observations"])
            if page["next_offset"] is None:
                break
            self.assertGreater(page["next_offset"], page["offset"])
            page = choose(current, past, offset=page["next_offset"], snapshot=first["snapshot"])
        self.assertEqual(collected, [f"try-{i}" for i in range(105)])
        pin = dict(snapshot=first["snapshot"], offset=first["next_offset"])
        for change in (dict(max_seconds=9), dict(compare_history=True), dict(direct_confirmation=True),
                       dict(policy=policy("past") | {"scope": "other"})):
            with self.assertRaisesRegex(ValueError, "snapshot"):
                choose(current, past, **pin, **change)
        with self.assertRaisesRegex(ValueError, "snapshot"):
            choose(current | {"planning_basis": "drift"}, past, **pin)
        past["evidence"][-1]["watch_issue"] = "unavailable"
        with self.assertRaisesRegex(ValueError, "snapshot"):
            choose(current, past, **pin)
