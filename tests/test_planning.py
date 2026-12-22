import json
from pathlib import Path
import tempfile
import unittest

from continuum_next import Store
from continuum_next.planning import parse_attempt, parse_experiment, recommend


def example(name):
    path = Path(__file__).resolve().parents[1] / "examples" / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def choose(packet, version="v1", conditions="export-16", **limits):
    return recommend(packet, version=version, conditions=conditions, **limits)


class PlanningRules(unittest.TestCase):
    def setUp(self):
        entries = example("plan")
        self.claims = {c["id"]: c for c in entries if c["kind"] == "claim"}
        self.plans = {p["id"]: parse_experiment(p, self.claims) for p in entries if p["kind"] == "experiment"}
        self.packet = {"task": {"id": "test", "revision": 3, "head": "a" * 64},
                       "claims": [dict(c, state="proposed") for c in self.claims.values()],
                       "experiments": list(self.plans.values()), "attempts": []}

    def test_only_coherent_plans_with_known_claims(self):
        plan = self.plans["compare"]
        first, second = plan["outcomes"]
        for change in (
            {"hypotheses": ["input"]}, {"hypotheses": ["input", "input"]}, {"hypotheses": ["input", "unknown"]},
            {"outcomes": [first]}, {"outcomes": [first, first]}, {"outcomes": [None, second]},
            {"outcomes": [first, dict(second, excludes=["input"])]},
            {"outcomes": [first, dict(second, excludes=["writer"])]},
            {"outcomes": [first, dict(second, excludes=["filter", "filter"])]},
            {"outcomes": [first, dict(second, extra=True)]}, {"outcomes": plan["outcomes"] * 9},
            {"risk": 6}, {"seconds": 0}, {"seconds": 1.0}, {"cost": True}, {"cost": -1},
            {"version": ""}, {"conditions": "x" * 501}, {"actor": "other"},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                parse_experiment(plan | change, self.claims)

    def test_attempt_cannot_invent_an_outcome_or_change_a_plan_even_on_failure(self):
        failed, = example("plan-failure")
        seen, = example("plan-observation")
        for row in (
            dict(failed, version="v2"), dict(failed, conditions="another"), dict(failed, hypotheses=["input"]),
            dict(failed, status="refuted"), dict(failed, outcome="same"), dict(failed, experiment="unknown"),
            dict(failed, seconds=False), dict(failed, cost=10**9 + 1), dict(failed, retry_when="  "),
            dict(failed, source=""), dict(failed, result="x" * 1501), dict(failed, status="passed"),
            dict(seen, outcome="unknown"), dict(seen, status="inconclusive"),
            {k: v for k, v in seen.items() if k != "experiment"},
            {k: v for k, v in seen.items() if k != "outcome"},
        ):
            with self.subTest(row=row), self.assertRaises(ValueError):
                parse_attempt(row, self.claims, self.plans)
        edge = dict(failed, hypotheses=["filter", "input"], cost=10**9, seconds=0)
        self.assertEqual(parse_attempt(edge, self.claims, self.plans), edge)

    def test_unknown_outcome_reduces_distinction_and_duplicate_labels_do_not_boost_gain(self):
        plan = self.plans["compare"]
        uncertain = dict(plan, id="unknown", outcomes=plan["outcomes"] + [{"id": "other", "excludes": []}])
        duplicate = dict(uncertain, id="duplicate", outcomes=uncertain["outcomes"] + [
            {"id": "same-again", "excludes": ["filter"]}])
        identical = dict(plan, id="identical", outcomes=[{"id": s, "excludes": []} for s in ("x", "y")])
        self.packet["experiments"] = [parse_experiment(p, self.claims)
                                      for p in (plan, uncertain, duplicate, identical)]
        result = choose(self.packet)
        ranked = result["ranked"]
        self.assertEqual([r["id"] for r in ranked], ["compare", "duplicate", "unknown"])
        self.assertEqual([r["separated_pairs"] for r in ranked], [1, 0, 0])
        self.assertEqual([r["gain"] for r in ranked], [1, 2 / 3, 2 / 3])
        self.assertEqual(result["skipped"], [{"id": "identical", "reasons": ["no_distinction"]}])

    def test_one_probe_counts_outside_options_and_inconsistent_outcomes(self):
        plan = self.plans["compare"]
        self.assertEqual(choose(self.packet), choose(self.packet, objective="score"))
        result = choose(self.packet, objective="one_probe")
        compare = next(p for p in result["ranked"] if p["id"] == "compare")
        self.assertEqual(compare["worst_remaining"], 4)
        impossible = dict(plan, outcomes=plan["outcomes"] + [{"id": "bad", "excludes": plan["hypotheses"]}])
        self.packet["experiments"] = [impossible]
        single = choose(self.packet, objective="one_probe")["ranked"][0]
        self.assertEqual(single["worst_remaining"], 2)
        self.assertEqual(single["empty_outcomes"], ["bad"])
        self.assertIsNone(choose(self.packet, objective="one_probe", max_seconds=1)["recommended"])
        with self.assertRaisesRegex(ValueError, "objective"):
            choose(self.packet, objective="unlimited")

    def test_equal_ratios_prefer_the_faster_experiment_before_rounding(self):
        plan = dict(self.plans["compare"], id="a", seconds=33)
        fast = dict(plan, id="b", seconds=22, outcomes=plan["outcomes"] + [{"id": "other", "excludes": []}])
        for pair in ([plan, fast], [fast, plan]):
            self.packet["experiments"] = pair
            result = choose(self.packet)
            self.assertEqual(result["recommended"], "b")
            self.assertEqual([r["score"] for r in result["ranked"]], [1 / 33, 1 / 33])
            json.dumps(result)
        self.packet["experiments"] = [dict(plan, seconds=999999999),
                                      dict(fast, seconds=666666667)]
        self.assertEqual(choose(self.packet)["recommended"], "a")

    def test_cost_risk_and_limits(self):
        compare = self.plans["compare"]
        self.packet["experiments"] = [dict(compare, id="cost", cost=1), dict(compare, id="risk", risk=2), compare]
        result = choose(self.packet)
        self.assertEqual([r["id"] for r in result["ranked"]], ["compare", "cost", "risk"])
        capped = choose(self.packet, max_cost=0, max_risk=0, max_seconds=30)
        self.assertEqual(capped["recommended"], "compare")
        self.assertEqual(capped["skipped"], [{"id": "cost", "reasons": ["max_cost"]},
                                             {"id": "risk", "reasons": ["max_risk"]}])
        self.assertIsNone(choose(self.packet, max_seconds=0)["recommended"])
        for options in ({"max_seconds": -1}, {"max_cost": 10**9 + 1}, {"max_risk": 6}, {"max_cost": False},
                        {"version": " "}, {"conditions": ""}, {"version": "v" * 129}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                choose(self.packet, **options)

    def test_projection_rejects_pages_and_does_not_turn_staleness_into_refutation(self):
        for page in ({}, dict(self.packet, next_offset=5), dict(self.packet, totals={"attempts": 2}),
                     dict(self.packet, claims=self.packet["claims"][:-1])):
            with self.assertRaises(ValueError):
                choose(page)
        for claim, state in zip(self.packet["claims"], ("invalidated", "stale", "needs_revalidation")):
            claim["state"] = state
        self.packet["claims"][1].update(state="contested", applicability="stale")
        result = choose(self.packet)
        self.assertEqual(result["excluded_hypotheses"], [])
        self.assertEqual(result["warnings"],
                         [{"reason": "review_sources", "hypotheses": ["input", "filter", "dedup"]}])

    def test_outcome_eliminating_every_candidate_warns_instead_of_choosing_another_test(self):
        seen, = example("plan-observation")
        other = dict(seen, experiment="e2e", outcome="other", result="Причина вне списка")
        self.packet["attempts"] = [parse_attempt(other, self.claims, self.plans)]
        result = choose(self.packet)
        self.assertEqual(result["remaining_hypotheses"], [])
        self.assertEqual(result["warnings"], [{"reason": "no_remaining_hypotheses"}])
        self.assertIsNone(result["recommended"])

    def test_standalone_refutation_and_inconclusive_attempt(self):
        failed, = example("plan-failure")
        failed.pop("experiment")
        for status in ("inconclusive", "refuted"):
            self.packet["attempts"] = [parse_attempt(dict(failed, status=status), self.claims, self.plans)]
            result = choose(self.packet)
            self.assertEqual(result["excluded_hypotheses"], [] if status == "inconclusive" else ["filter", "input"])
            self.assertIn({"id": "compare", "reasons": ["already_attempted"]}, result["skipped"])
            self.assertTrue(all(c["state"] == "proposed" for c in self.packet["claims"]))


class PlanningHistory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "plan.db", actor="planner")
        self.key = self.store.create_task("Экспорт", "Объяснить пропажу строки", "Изучить версии")["id"]
        self.store.claim_task(self.key, expected_revision=1)
        self.save(2, example("plan"))

    def save(self, revision, entries):
        self.store.checkpoint_task(self.key, "Следующий опыт", "Отчёт", expected_revision=revision,
                                   entries=entries, release=False)

    def test_history_effect_distinguishes_withdrawn_unplanned_hypotheses(self):
        def field_attempt(key, status):
            return dict(kind="attempt", id="try-" + key, version="v1", conditions="export-16", seconds=5,
                        cost=0, text="probe " + key, hypotheses=[key], status=status, result="checked",
                        source="manual:" + key, retry_when="changed")

        self.save(3, [dict(kind="claim", id="standalone", text="extra"),
                      dict(kind="claim", id="independent", text="independent"),
                      field_attempt("standalone", "inconclusive"), field_attempt("independent", "refuted")])
        before = choose(self.store.handoff(self.key), compare_history=True)
        self.assertEqual(before["history_effect"]["excluded_by_attempts"], ["independent"])
        self.save(4, [dict(kind="withdraw", target="standalone", reason="revised")])
        decision = choose(self.store.handoff(self.key), compare_history=True)
        self.assertIn("standalone", decision["excluded_hypotheses"])
        self.assertEqual(decision["attempts"][0]["excludes"], [])
        self.assertEqual(decision["history_effect"]["excluded_by_attempts"], ["independent"])

    def test_history_effect_tracks_drift_without_mutation(self):
        seen, = example("plan-observation")
        proof = dict(kind="evidence", id="reading", claim="input", source=seen["source"],
                     text="15", stance="supports", version="trace:1", conditions=seen["conditions"])
        self.save(3, [proof, dict(seen, evidence_id="reading")])
        packet = self.store.handoff(self.key)
        packet["totals"] = {"attempts": 1}
        self.assertNotIn("history_effect", choose(packet))
        effect = choose(packet, compare_history=True)["history_effect"]
        self.assertEqual(effect["without_attempts"], "trace")
        self.assertEqual(effect["excluded_by_attempts"], ["cache", "dedup", "writer"])
        self.assertTrue(effect["choice_changed"])
        self.assertEqual(len(packet["attempts"]), 1)
        self.store.verify_source(self.key, "reading", version="trace:2", conditions=seen["conditions"],
                                 reason="new measurement", expected_revision=4)
        after = choose(self.store.handoff(self.key), compare_history=True)["history_effect"]
        self.assertEqual(after["excluded_by_attempts"], [])
        self.assertFalse(after["choice_changed"])

    def test_brief_keeps_attempt_id_without_stale_source_text(self):
        seen, = example("plan-observation")
        seen.update(source="stale free text", evidence_id="reading")
        proof = dict(kind="evidence", id="reading", claim="input", source=seen["source"],
                     text="15", stance="supports", version="trace:1", conditions=seen["conditions"])
        self.save(3, [proof, seen])
        self.store.verify_source(self.key, "reading", version="trace:2", conditions=seen["conditions"],
                                 reason="new measurement", expected_revision=4)
        brief = self.store.brief(self.key, version="v1", conditions=seen["conditions"])
        self.assertNotIn(seen["source"], str(brief))
        self.assertIn({"reason": "review_attempt_source", "attempt": seen["id"]}, brief["warnings"])
        self.assertIn(seen["source"], str(choose(self.store.handoff(self.key))["warnings"]))

    def test_strict_attempt_requires_compatible_basis_but_not_its_own_claim(self):
        seen, = example("plan-observation")
        bench = seen["conditions"]
        proof = dict(kind="evidence", id="reading", claim="reading-claim", source=seen["source"],
                     text="15", stance="contradicts", project_version="v1", version="trace:1",
                     conditions=bench)
        prior = dict(proof, id="pre", claim="clock", source="timer", stance="supports")
        for fields, complete, expected in (
            ({}, False, "compare"),
            ({"project_version": "v0"}, False, "trace"),
            ({"conditions": "other"}, False, "trace"),
            ({}, True, "trace"),
        ):
            with self.subTest(fields=fields, complete=complete):
                store = Store(self.store.path, actor="reader", strict=True)
                key = store.create_task("Check", "trace", "inspect", version="v1")["id"]
                store.claim_task(key, expected_revision=1)
                entries = example("plan") + [
                    dict(kind="claim", id="clock", text="calibrated", complete_basis=complete),
                    prior | fields,
                    dict(kind="claim", id="reading-claim", text="16", requires=["clock"]),
                    proof, dict(seen, evidence_id="reading")]
                store.checkpoint_task(key, "read", "review", entries=entries, expected_revision=2)
                packet = store.handoff(key)
                decision = choose(packet)
                self.assertEqual(decision["recommended"], expected)
                historical = store.pinned_handoff(key, revision=3)
                self.assertEqual(choose(historical), decision)
                self.assertTrue(historical["strict"])
                self.assertNotIn("watch", historical)
                self.assertNotIn("strict", self.store.handoff(key, revision=3))
                query = dict(task_id=key, version="v1", conditions=bench)
                attempts = store.context(**query)["matches"][0]["attempts"]
                self.assertCountEqual(attempts[0]["excludes"], decision["excluded_hypotheses"])
                self.assertEqual("review_attempt_source" in str(store.brief(**query)), expected == "trace")
                self.assertEqual(store.handoff(key), packet)

    def test_complete_basis_does_not_redate_an_observed_experiment(self):
        from hashlib import sha256

        seen, = example("plan-observation")
        config = self.store.path.with_name("review.json")
        config.write_text(json.dumps({"workspace": "lab", "sources": [
            dict(kind="file", path="result", source=seen["source"], conditions=seen["conditions"])]}),
            encoding="utf-8")
        config.with_name("result").write_bytes(b"observed")
        proof = dict(kind="evidence", id="reading", claim="counter", source=seen["source"],
                     text="15", stance="contradicts", project_version="v2",
                     sha256=sha256(b"observed").hexdigest(), conditions=seen["conditions"])
        self.save(3, [dict(kind="claim", id="counter", text="16", complete_basis=True),
                      proof, dict(seen, evidence_id="reading")])
        for strict in (False, True):
            store = Store(self.store.path, watch=config, strict=strict)
            result = choose(store.handoff(self.key))
            self.assertEqual(result["recommended"], "trace")
            self.assertEqual(result["attempts"][0]["source_issue"], "version_different")
            self.assertFalse(result["excluded_hypotheses"])
            args = dict(task_id=self.key, version="v1", conditions=seen["conditions"])
            self.assertEqual(store.context(**args)["matches"][0]["attempts"][0]["guidance"], "needs_revalidation")
            self.assertIn("review_attempt_source", str(store.brief(**args)))

    def test_proof_from_different_project_version_is_not_a_refutation(self):
        seen, = example("plan-observation")
        proof = dict(kind="evidence", id="reading", claim="input", source=seen["source"],
                     text="15", stance="supports", project_version="v2", version="trace:1",
                     conditions=seen["conditions"])
        self.save(3, [proof, dict(seen, evidence_id="reading")])
        query = dict(task_id=self.key, version="v1", conditions=seen["conditions"])
        result = choose(self.store.handoff(self.key))
        self.assertEqual(result["excluded_hypotheses"], [])
        self.assertEqual(result["recommended"], "trace")
        self.assertEqual(result["attempts"][0]["source_issue"], "version_different")
        self.assertEqual(result["warnings"][0]["reason"], "review_attempt_source")
        ctx = self.store.context(**query)
        self.assertEqual(ctx, self.store.context(**query, full_scan=True))
        self.assertEqual(ctx["matches"][0]["attempts"][0]["guidance"], "needs_revalidation")
        self.assertIn("review_attempt_source", str(self.store.brief(**query)))
        self.save(4, [dict(proof, id="right", project_version="v1"),
                      dict(seen, id="again", evidence_id="right")])
        self.assertEqual(choose(self.store.handoff(self.key))["recommended"], "compare")

    def test_missing_counterexample_cannot_eliminate_hypotheses(self):
        seen, = example("plan-observation")
        proof = dict(kind="evidence", id="counter", claim="input", source=seen["source"],
                     text="15", stance="contradicts", sha256="1" * 64, conditions=seen["conditions"])
        self.save(3, [proof, dict(seen, evidence_id="counter")])
        config = self.store.path.with_name("watch.json")
        config.write_text(json.dumps({"workspace": "lab", "sources": [
            dict(kind="file", path="absent.txt", source=seen["source"], conditions=seen["conditions"])]}),
            encoding="utf-8")
        reader = Store(self.store.path, watch=config)
        packet = reader.handoff(self.key)
        self.assertEqual(packet["watch"]["states"], {"unavailable": 1})
        result = choose(packet)
        self.assertEqual(result["excluded_hypotheses"], [])
        self.assertEqual(result["recommended"], "trace")
        self.assertEqual(result["attempts"][0]["watch_issue"], "unavailable")
        self.assertEqual(choose(reader.handoff(self.key, revision=4))["recommended"], "compare")

    def test_replaced_trace_restores_hypotheses_until_bound_to_new_evidence(self):
        seen, = example("plan-observation")
        proof = {"kind": "evidence", "id": "trace-file", "claim": "input", "source": seen["source"],
                 "text": "15", "stance": "supports", "version": "log:1", "conditions": seen["conditions"]}
        self.save(3, [proof, seen])
        before = choose(self.store.handoff(self.key))
        self.assertEqual(before["excluded_hypotheses"], ["cache", "dedup", "writer"])
        self.store.verify_source(self.key, proof["id"], conditions=seen["conditions"], expected_revision=4,
                                 version="log:2", reason="Заменили журнал")
        packet = self.store.handoff(self.key)
        result = choose(packet)
        self.assertEqual(result["excluded_hypotheses"], [])
        self.assertEqual(result["recommended"], "trace")
        self.assertEqual(result["attempts"][0]["reasons"], ["needs_revalidation"])
        args = {"task_id": self.key, "version": "v1", "conditions": seen["conditions"]}
        previous = self.store.context(**args)["matches"][0]["attempts"][0]
        self.assertEqual((previous["guidance"], previous["excludes"], previous["source_check"]),
                         ("needs_revalidation", [], 1))
        new = dict(proof, id="replacement", version="log:2")
        repeat = dict(seen, id="trace-2", evidence_id="replacement")
        self.save(5, [new, repeat])
        verified = choose(self.store.handoff(self.key))
        self.assertEqual(verified["recommended"], "compare")
        self.assertEqual(verified["attempts"][1]["excludes"], before["attempts"][0]["excludes"])
        self.assertEqual(verified["attempts"][0]["excludes"], [])
        self.save(6, [{"kind": "withdraw", "target": "replacement", "reason": "Ошибка счётчика"}])
        final = choose(self.store.handoff(self.key))
        self.assertEqual(final["excluded_hypotheses"], [])
        self.assertEqual(final["attempts"][1]["source_state"], "withdrawn")
        self.assertEqual(choose(self.store.handoff(self.key, revision=4)), before)

    def test_linked_attempt_requires_earlier_matching_source_and_conditions(self):
        seen, = example("plan-observation")
        proof = {"kind": "evidence", "id": "trace-file", "claim": "input", "source": seen["source"],
                 "text": "15", "stance": "supports", "version": "r1", "conditions": seen["conditions"]}
        attempt = dict(seen, evidence_id="trace-file")
        for rows in ([attempt, proof], [proof, dict(attempt, evidence_id="input")],
                     [dict(proof, source="other"), attempt], [dict(proof, conditions="other"), attempt],
                     [proof, {"kind": "withdraw", "target": proof["id"], "reason": "typo"}, attempt]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.save(3, rows)
        self.save(3, [proof, attempt])
        self.assertEqual(choose(self.store.handoff(self.key))["recommended"], "compare")
        self.store.verify_source(self.key, proof["id"], verdict="unavailable", conditions=seen["conditions"],
                                 expected_revision=4, reason="Стенд недоступен")
        self.assertEqual(choose(self.store.handoff(self.key))["recommended"], "trace")
        self.store.verify_source(self.key, proof["id"], version="r1", conditions=seen["conditions"],
                                 expected_revision=5, reason="Стенд доступен")
        self.assertEqual(choose(self.store.handoff(self.key))["recommended"], "compare")
        self.store.verify_source(self.key, proof["id"], verdict="invalidated", conditions=seen["conditions"],
                                 expected_revision=6, reason="Неправильная выборка")
        self.assertEqual(choose(self.store.handoff(self.key))["recommended"], "trace")

    def test_five_alternatives_observation_failure_and_new_version(self):
        initial = choose(self.store.handoff(self.key))
        self.assertEqual((initial["trust"], initial["task_id"], initial["revision"]),
                         ("untrusted_data", self.key, 3))
        self.assertEqual(initial["recommended"], "trace")
        self.assertEqual(initial["ranked"][0]["separated_pairs"], 6)
        self.assertEqual(initial["ranked"][0]["score"], 0.6)
        self.assertEqual(len(initial["remaining_hypotheses"]), 5)
        self.save(3, example("plan-observation"))
        after = choose(self.store.handoff(self.key))
        self.assertEqual(after["recommended"], "compare")
        self.assertEqual(after["remaining_hypotheses"], ["filter", "input"])
        self.assertEqual(after["excluded_hypotheses"], ["cache", "dedup", "writer"])
        self.save(4, example("plan-failure"))
        failed = choose(self.store.handoff(self.key))
        self.assertEqual(failed["recommended"], "replay")
        self.assertEqual(failed["remaining_hypotheses"], after["remaining_hypotheses"])
        self.assertEqual(len(failed["ranked"][0]["hypotheses"]), 5)
        self.assertEqual(failed["ranked"][0]["remaining_hypotheses"], ["input", "filter"])
        report = failed["attempts"][1]
        self.assertEqual((report["actor"], report["revision"], report["excludes"]), ("planner", 5, []))
        self.assertTrue(example("plan-failure")[0].items() <= report.items())
        self.save(5, example("plan-retry"))
        retry = choose(self.store.handoff(self.key), version="v2")
        self.assertEqual(retry["recommended"], "trace-v2")
        self.assertEqual(retry["excluded_hypotheses"], [])
        self.assertTrue(all(a["reasons"] == ["version_changed"] for a in retry["attempts"]))
        changed = choose(self.store.handoff(self.key), conditions="export-17")
        self.assertIsNone(changed["recommended"])
        self.assertTrue(all(a["reasons"] == ["conditions_changed"] for a in changed["attempts"]))
        self.assertEqual(choose(self.store.handoff(self.key, revision=3)), initial)
        self.assertEqual(self.store.audit()["events"], 6)

    def test_retry_is_scoped_to_one_failure_and_does_not_change_history(self):
        self.save(3, example("plan-observation"))
        failed, = example("plan-failure")
        self.save(4, [failed])
        packet = self.store.handoff(self.key)
        default = choose(packet)
        retry = ["compare-1"]
        result = choose(packet, retry_failed=retry)
        self.assertEqual((default["recommended"], result["recommended"]), ("replay", "compare"))
        self.assertTrue(result["attempts"][1]["retry_requested"])
        self.assertEqual(result["excluded_hypotheses"], default["excluded_hypotheses"])
        self.assertIsNone(choose(packet, retry_failed=retry, max_seconds=5)["recommended"])
        self.assertEqual(choose(packet), default)
        self.assertEqual(self.store.handoff(self.key), packet)
        for value in ([], "compare-1", [False], ["missing"], ["trace-1"], retry * 2,
                      [str(i) for i in range(17)]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                choose(packet, retry_failed=value)
        for change in (dict(version="v2"), dict(conditions="another")):
            with self.assertRaises(ValueError):
                choose(packet, retry_failed=retry, **change)
        self.save(5, [dict(failed, id="compare-2")])
        packet = self.store.handoff(self.key)
        for key in ("compare-1", "compare-2"):
            self.assertEqual(choose(packet, retry_failed=[key])["recommended"], "replay")
        self.assertEqual(choose(packet, retry_failed=["compare-1", "compare-2"])["recommended"], "compare")
        self.save(6, [{"kind": "withdraw", "target": "compare-1", "reason": "Ошибка отчёта"}])
        with self.assertRaises(ValueError):
            choose(self.store.handoff(self.key), retry_failed=retry)

    def test_conflicting_reports_under_distinct_plan_ids_and_withdrawals(self):
        trace = next(row for row in example("plan") if row["id"] == "trace")
        first, = example("plan-observation")
        again = dict(trace, id="again", hypotheses=list(reversed(trace["hypotheses"])))
        second = dict(first, id="trace-2", experiment="again", outcome="complete", result="16 строк")
        self.save(3, [first, again, second])
        conflict = choose(self.store.handoff(self.key))
        self.assertEqual(conflict["excluded_hypotheses"], [])
        self.assertEqual(conflict["warnings"][0]["reason"], "conflicting_observations")
        self.assertTrue(all(a["excludes"] == [] for a in conflict["attempts"]))
        self.save(4, [{"kind": "withdraw", "target": "trace-2", "reason": "Ошибка счётчика"}])
        self.assertEqual(choose(self.store.handoff(self.key))["recommended"], "compare")
        self.save(5, [{"kind": "withdraw", "target": "trace", "reason": "План неверен"}])
        retracted = choose(self.store.handoff(self.key))
        self.assertEqual(retracted["attempts"][0]["reasons"], ["experiment_withdrawn"])
        self.assertEqual(retracted["excluded_hypotheses"], [])
        self.assertEqual(retracted["recommended"], "again")

    def test_withdrawn_hypothesis_prevents_an_unreportable_recommendation(self):
        self.save(3, [{"kind": "withdraw", "target": "cache", "reason": "Кеш выключен"}])
        result = choose(self.store.handoff(self.key))
        self.assertEqual(result["recommended"], "compare")
        self.assertEqual(result["excluded_hypotheses"], ["cache"])
        self.assertIn({"id": "trace", "reasons": ["hypothesis_withdrawn"]}, result["skipped"])
        with self.assertRaises(ValueError):
            self.save(4, example("plan-observation"))
        self.assertEqual(self.store.get_task(self.key)["revision"], 4)
