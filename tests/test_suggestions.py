import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from continuum_next import ConflictError, Store
from continuum_next.ledger import canonical
from continuum_next.suggestions import save_suggestions, suggest


def signal(**values):
    return {"source": "ci:export", "conditions": "linux", "project_version": "v1", **values}


class Suggestions(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.store = Store(Path(work.name) / "journal.db", actor="author")
        self.key = self.store.create_task("Экспорт", "Проверить строки", "Запуск", version="v1")["id"]
        self.store.claim_task(self.key, expected_revision=1)
        self.rev = 2

    def publish(self, *entries, release=False):
        saved = self.store.checkpoint_task(self.key, "проверить", "результат", expected_revision=self.rev,
                                           release=release, entries=list(entries))
        self.rev = saved["revision"]

    def preview(self, signals):
        return suggest(self.store, self.key, signals)

    def save(self, signals, **options):
        result = save_suggestions(self.store, self.key, signals, expected_revision=self.rev, result="OK",
                                  next_step="Сверить", release=False, **options)
        if result["recorded"]:
            self.rev = result["task"]["revision"]
        return result

    def receipt(self, rows, *, verify=True):
        raw = canonical(rows).encode()
        digest = sha256(raw).hexdigest()
        self.publish(
            {"kind": "claim", "id": "report", "text": "Отчёт собран"},
            {"kind": "evidence", "id": "run", "source": "ci:export", "claim": "report", "stance": "supports",
             "text": "Получены результаты", "sha256": digest, "conditions": "linux"},
            {"kind": "claim", "id": "rows", "test": "test_rows", "text": "Счётчик верен"},
            {"kind": "claim", "id": "schema", "test": "test_schema", "text": 'test_schema == "XML"'},
            {"kind": "claim", "id": "bench", "test": "test_bench", "text": "Стенд готов"},
            release=verify,
        )
        if verify:
            self.store = Store(self.store.path, actor="reviewer")
            self.store.claim_task(self.key, expected_revision=self.rev)
            self.store.verify_source(self.key, "run", expected_revision=self.rev + 1, sha256=digest,
                                     conditions="linux", reason="Сверены байты отчёта")
            self.rev += 2
        return raw

    def test_handoff_infers_links_and_never_promotes_hypotheses(self):
        signals = [
            signal(check="test_count", output="internal trace\nRan 3 tests in 0.310s\n\nOK\n"),
            signal(check="test_count", output="=== 3 passed in 1.99s ==="),
            signal(hypothesis="Клиент принимает контракт", depends_on=["test_count"]),
            signal(hypothesis="Возможно, виноват фильтр"),
            signal(check="latency", actual=154, expected=150, op="<="),
            signal(check="latency", blocked="Стенд недоступен", seconds=3, cost=0, retry_when="Завтра"),
            signal(check="test_count", output="Running..\n50%"),
            signal(hypothesis="Неизвестная предпосылка", depends_on=["typo"]),
            signal(check="test_count", project_version="v0", output="2 passed in 1s"),
            {"check": "no-source", "actual": 2, "expected": 4},
        ]
        before = self.store.audit()
        preview = self.preview(signals)
        self.assertEqual(preview, self.save(signals))
        self.assertEqual(self.store.audit(), before)
        self.assertFalse(preview["recorded"])
        self.assertNotIn("internal trace", canonical(preview))
        self.assertEqual([x["type"] for x in preview["candidates"]],
                         ["test", "dependency", "hypothesis", "counterexample", "attempt"])
        self.assertEqual([x["reason"] for x in preview["skipped"]], [
            "duplicate", "no_final_summary", "unknown_dependency", "project_version_mismatch",
            "missing_source_or_conditions",
        ])
        self.assertFalse(any(c["auto_eligible"] for c in preview["candidates"]))
        self.assertTrue(self.save(signals, accept=preview["digest"])["recorded"])
        packet = self.store.handoff(self.key)
        count, client, guess, latency = packet["claims"]
        self.assertEqual([c["state"] for c in packet["claims"]], ["supported", "proposed", "proposed", "contested"])
        self.assertEqual(client["requires"], [count["id"]])
        self.assertEqual(packet["attempts"][0]["hypotheses"], [latency["id"]])
        card = self.store.context(task_id=self.key, version="v1", conditions="linux")["matches"][0]
        self.assertEqual(card["attempts"][0]["guidance"], "avoid_repeat")
        self.assertEqual(card["attempts"][0]["excludes"], [])
        self.assertEqual(self.preview(signals)["candidates"], [])
        with self.assertRaises(ConflictError):
            self.store.finish_task(self.key, "ok", expected_revision=self.rev, conclusions=[guess["id"]])

    def test_review_groups_preserve_earlier_links_and_both_sides_of_disagreements(self):
        self.publish({"kind": "claim", "id": "a", "text": "Variant A"},
                     {"kind": "claim", "id": "b", "text": "Variant B", "alternatives": ["a"]},
                     {"kind": "claim", "id": "c", "text": "Variant C", "requires": ["b"]})
        rows = [signal(hypothesis="Следствие", inputs=["ci:precheck"]),
                signal(check="a", output="1 passed in 1s"),
                signal(check="other", output="1 passed in 1s"),
                signal(check="new", source="ci:precheck", output="1 passed in 1s"),
                signal(check="c", output="1 passed in 1s"),
                signal(check="other", output="1 failed in 1s"),
                signal(check="other", output="...")]
        before = self.store.audit()
        preview = self.preview(rows)
        self.assertEqual(preview["groups"], [{"id": 0, "signals": [0, 3]}, {"id": 1, "signals": [1, 4]},
                                             {"id": 2, "signals": [2, 5]}])
        self.assertEqual(preview["candidates"][-1]["signal"], 0)
        self.assertEqual(preview["skipped"][0]["signal"], 6)
        self.assertEqual(preview["digest"], self.preview(rows)["digest"])
        self.assertEqual(before, self.store.audit())

    def test_group_selection_preserves_disagreement_and_full_report_binding(self):
        rows = [signal(check="x", output="1 passed in 1s"), signal(check="y", output="1 passed in 1s"),
                signal(check="x", output="1 failed in 1s"), signal(check="z", output="1 passed in 1s")]
        preview = self.preview(rows)
        digest = preview["digest"]
        before = self.store.audit()
        for bad in ([], [True], [0, 0], [2], [-1], [1, 123], "1"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.save(rows, accept=digest, groups=bad)
        with self.assertRaises(ValueError):
            self.save(rows, groups=[0], auto_types=["test"])
        changed = [*rows[:3], signal(check="different", output="1 passed in 1s")]
        with self.assertRaises(ConflictError):
            self.save(changed, accept=digest, groups=[0])
        self.assertEqual(self.store.audit(), before)
        saved = self.save(rows, accept=digest, groups=[1, 0])
        self.assertEqual(saved["report_sha256"], preview["report_sha256"])
        self.assertEqual(saved["selected_groups"], [0, 1])
        self.assertEqual(saved["task"]["revision"], 3)
        self.assertEqual([(c["test"], c["state"]) for c in self.store.handoff(self.key)["claims"]],
                         [("x", "contested"), ("y", "supported")])

    def test_real_test_summaries_do_not_turn_skips_or_infra_errors_into_counterexamples(self):
        self.publish({"kind": "claim", "id": "rows", "test": "test_rows", "text": "Счётчик верен"})
        signals = [
            signal(check="test_rows", output="Ran 2 tests in 0.420s\n\nFAILED (failures=1)"),
            signal(check="test_rows", output="1 failed, 1 passed in 3s"),
            signal(check="test_rows", output="1 passed, 1 error in 1.20s", seconds=2, cost=0),
            signal(check="test_rows", output="Ran 2 tests in 1s\nOK (skipped=1)", seconds=1, cost=1),
            signal(check="test_rows", output="Ran 0 tests in 0.000s\nOK"),
            signal(check="test_rows", output="2 passed in 0.43s\n1 failed in 0.8s"),
            signal(check="test_rows", output="1 skipped in 0.1s"),
            signal(check="test_rows", output="OK"),
        ]
        preview = self.preview(signals)
        self.assertEqual([c["type"] for c in preview["candidates"]], ["counterexample", "attempt", "attempt"])
        self.assertEqual([c["signal"] for c in preview["skipped"]], [1, 4, 5, 6, 7])
        self.assertTrue(all(c["entries"][0]["status"] == "failed" for c in preview["candidates"][1:]))
        self.assertEqual(preview["candidates"][0]["entries"][0]["stance"], "contradicts")

    def test_exit_code_only_accepts_integers_with_test_output(self):
        for code in (False, True, None, "0", 0.0, [], {}):
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, "exit_code"):
                self.preview([signal(check="unit", output="1 passed", exit_code=code)])
        with self.assertRaisesRegex(ValueError, "exit_code"):
            self.preview([signal(check="unit", actual=1, expected=1, exit_code=0)])

    def test_nonzero_process_cannot_support_a_check_even_with_a_verified_report(self):
        rows = [signal(check="test_rows", output="1 passed", exit_code=2, seconds=1, cost=0),
                signal(check="test_other", output="Ran 1 test in 1s\nOK", exit_code=-9),
                signal(check="test_fail", output="1 failed", exit_code=1),
                signal(check="test_ok", output="1 passed", exit_code=0)]
        raw = self.receipt(rows)
        preview = self.save(raw, auto_types=["test"])
        self.assertFalse(preview["recorded"])
        attempt, failure, success = preview["candidates"]
        self.assertEqual(attempt["type"], "attempt")
        self.assertEqual(failure["entries"][-1]["stance"], "contradicts")
        self.assertEqual(success["entries"][-1]["stance"], "supports")
        self.assertEqual(preview["skipped"], [{"signal": 1, "reason": "attempt_needs_project_version_seconds_cost"}])

    def test_skipped_incomplete_run_prevents_auto_support_for_the_same_claim(self):
        rows = [signal(check="test_rows", output="3 passed", exit_code=0),
                signal(check="test_rows", output="1 passed", exit_code=2),
                signal(check="test_bench", output="1 passed", exit_code=0)]
        raw = self.receipt(rows)
        unfinished = dict(rows[1], output="Process interrupted")
        for order in (rows, rows[::-1], [rows[0], unfinished]):
            preview = self.preview(order)
            mixed, = [c for c in preview["candidates"] if c["claims"] == ["rows"]]
            self.assertEqual(mixed["auto_blocked"], "mixed_outcomes")
        auto = self.save(raw, auto_types=["test"])
        mixed, single = auto["candidates"]
        self.assertEqual(mixed["auto_blocked"], "mixed_outcomes")
        self.assertTrue(single["auto_eligible"])
        self.assertEqual(auto["published"], [single["entries"][0]["id"]])

    def test_interrupted_failure_needs_review_and_missing_footer_records_only_an_attempt(self):
        rows = [signal(check="test_rows", output="1 failed", exit_code=2),
                signal(check="test_bench", output="Process interrupted", exit_code=2, seconds=2, cost=0)]
        preview = self.save(self.receipt(rows), auto_types=["counterexample"])
        self.assertFalse(preview["recorded"])
        failure, interrupted = preview["candidates"]
        self.assertEqual((failure["type"], failure["auto_blocked"]), ("counterexample", "partial_run"))
        self.assertEqual(interrupted["type"], "attempt")

    def test_pytest_subtests_do_not_replace_or_inflate_the_suite_total(self):
        preview = self.preview([
            signal(check="test_rows", output="45 passed, 4 subtests passed in 26.54s"),
            signal(check="test_missing", output="4 subtests passed in 0.1s"),
            signal(check="test_failure", output="1 failed, 1 subtest passed in 0.2s"),
            signal(check="test_errors", output="4 passed, 1 error, 2 subtests passed in 0.1s"),
            signal(check="test_incomplete", output="4 passed, 1 subtest failed in 0.2s")])
        self.assertEqual([x["type"] for x in preview["candidates"]], ["test", "counterexample"])
        self.assertEqual(preview["candidates"][0]["entries"][-1]["text"], "test_rows: 45 passed, 4 subtests passed")
        self.assertEqual([c["signal"] for c in preview["skipped"]], [1, 3, 4])

    def test_no_guessing_from_similar_names_changed_thresholds_or_withdrawn_nodes(self):
        self.publish(
            {"kind": "claim", "id": "cache", "text": "активен", "test": "shared"},
            {"kind": "claim", "id": "clock", "text": "точны", "test": "shared"},
            {"kind": "claim", "id": "old", "text": "отозван"},
            {"kind": "withdraw", "target": "old", "reason": "другая версия"},
        )
        results = self.preview([
            signal(check="shared", output="2 passed"),
            signal(check="old", output="2 passed"),
            signal(check="cache", output="2 passed"),
            signal(check="cache2", actual=5, expected=5),
            signal(check="cache2", actual=6, expected=6),
            signal(check="cache2", conditions="stage", actual=5, expected=5),
        ])
        self.assertEqual([x["reason"] for x in results["skipped"]],
                         ["ambiguous_target", "withdrawn_target", "different_check",
                          "ambiguous_criterion", "ambiguous_criterion"])
        self.assertEqual(len(results["candidates"]), 1)
        self.assertEqual(results["candidates"][0]["conditions"], "stage")
        self.assertEqual(results["candidates"][0]["signal"], 5)
        self.assertNotIn("cache", results["candidates"][0]["claims"])
        self.assertIn("переименовали", results["candidates"][0]["warning"])
        self.assertIn("несколько выводов", results["skipped"][0]["warning"].lower())

    def test_unittest_subtests_do_not_invent_pass_counts(self):
        from io import StringIO

        class Suite(unittest.TestCase):
            def test_many(self):
                for i in range(3):
                    with self.subTest(i=i):
                        self.fail("diagnostic only")

            def test_other(self):
                pass

        stream = StringIO()
        run = unittest.TextTestRunner(stream=stream).run(unittest.defaultTestLoader.loadTestsFromTestCase(Suite))
        self.assertEqual((run.testsRun, len(run.failures)), (2, 3))
        result = self.preview([signal(check="x", output=stream.getvalue())])
        self.assertEqual(result["candidates"][0]["type"], "counterexample")
        self.assertEqual(result["candidates"][0]["entries"][-1]["text"], "x: 2 tests run, 3 failures")
        self.assertNotIn("diagnostic only", canonical(result))

    def test_only_summary_boundaries_count_not_a_log_prefix(self):
        final = "1 passed in 1.25s"
        for prefix in ("1 failed download", "2 warnings emitted", "1 passedThrough"):
            result = self.preview([signal(check="x", output=prefix + "\n" + final)])
            self.assertEqual(result["candidates"][0]["type"], "test")
            self.assertNotIn(prefix, canonical(result))
        for output in ("1 failed\n" + final, "0 passed\n" + final, "1 failed, 2 unknown\n" + final,
                       "Ran 1 test in ...s\nOK", "1 passed in 1..25s"):
            self.assertEqual(self.preview([signal(check="x", output=output)])["candidates"], [])

    def test_node_partial_failures_require_manual_review_even_with_a_verified_report(self):
        tap = ("# tests 3\n# suites 1\n# pass 1\n# fail 1\n# cancelled 0\n"
               "# skipped 1\n# todo 0\n# duration_ms 110.2")
        raw = self.receipt([signal(check="test_rows", output=tap)])
        preview = self.save(raw, auto_types=["counterexample"])
        self.assertFalse(preview["recorded"])
        item, = preview["candidates"]
        self.assertEqual((item["type"], item["auto_blocked"]), ("counterexample", "partial_run"))
        self.assertIn("1 skipped", item["entries"][-1]["text"])
        self.assertEqual(self.preview([signal(check="z", output=tap.replace("tests 3", "tests 2"))])["candidates"], [])
        for field in ("cancelled", "todo"):
            spec = tap.replace("#", "ℹ").replace("skipped 1", "skipped 0").replace(field + " 0", field + " 1")
            item, = self.preview([signal(check="test_rows", output=spec)])["candidates"]
            self.assertIn("1 " + field, item["entries"][-1]["text"])
        self.save(raw, accept=preview["digest"])
        self.assertEqual(self.store.handoff(self.key)["claims"][1]["state"], "contested")

    def test_hook_diagnostics_do_not_turn_failed_setup_into_counterevidence(self):
        tap = ("# tests 2\n# suites 0\n# pass 0\n# fail 1\n# cancelled 0\n"
               "# skipped 1\n# todo 0\n# duration_ms 110.2")
        spec = tap.replace("#", "ℹ") + "\n✖ failing tests:\n  at TestHook.run (node:internal/test_runner/test:1:2)"
        output = "not ok 1 - setup\n  failureType: 'hookFailed'\n" + tap
        rows = [signal(check=f"case{i}", output=text, seconds=2, cost=0) for i, text in enumerate((output, spec))]
        preview = self.preview(rows)
        self.assertEqual([x["type"] for x in preview["candidates"]], ["attempt", "attempt"])
        self.save(rows, accept=preview["digest"])
        self.assertEqual(self.store.handoff(self.key)["evidence"], [])

    def test_node_hook_failure_is_not_positive_evidence(self):
        tap = ("# tests 1\n# suites 1\n# pass 1\n# fail 0\n# cancelled 0\n"
               "# skipped 0\n# todo 0\n# duration_ms 110.2")
        spec = tap.replace("#", "ℹ")
        diagnostic = "\n✖ failing tests:\nprivate stack"
        rows = [signal(check=f"case{i}", seconds=1, cost=0, output=output)
                for i, output in enumerate(["not ok 1 - suite\n" + tap, spec + diagnostic,
                                            spec.replace("pass 1", "pass 0").replace("todo 0", "todo 1") + diagnostic,
                                            spec + "\nunrelated", tap + "\n" + tap])]
        preview = self.preview(rows)
        self.assertEqual([c["type"] for c in preview["candidates"]], ["attempt"] * 3)
        self.assertEqual([s["signal"] for s in preview["skipped"]], [3, 4])
        self.assertNotIn("private stack", canonical(preview))
        self.save(rows, accept=preview["digest"])
        self.assertFalse(self.store.handoff(self.key)["evidence"])

    def test_first_blocked_run_creates_only_a_proposal_with_attempt(self):
        signals = [signal(check="client_test", seconds=1, cost=0, output=(
            "# tests 2\n# suites 0\n# pass 1\n# fail 0\n# cancelled 0\n# skipped 1\n# todo 0\n# duration_ms 110.2"
        ))]
        preview = self.preview(signals)
        self.assertEqual(preview["candidates"][0]["type"], "attempt")
        self.save(signals, accept=preview["digest"])
        packet = self.store.handoff(self.key)
        self.assertEqual(packet["claims"][0]["state"], "proposed")
        self.assertEqual(packet["evidence"], [])
        self.assertEqual(packet["attempts"][0]["hypotheses"], [packet["claims"][0]["id"]])

    def test_no_auto_without_independent_check_and_selected_types(self):
        signals = [signal(check="test_rows", output="1 passed")]
        self.receipt(signals, verify=False)
        self.store.verify_source(self.key, "run", expected_revision=self.rev,
                                 sha256=sha256(canonical(signals).encode()).hexdigest(),
                                 conditions="linux", reason="Сверка того же автора")
        self.rev += 1
        before = self.store.audit()
        self.assertFalse(self.save(signals, auto_types=["test"])["recorded"])
        self.assertEqual(self.store.audit(), before)

    def test_verified_auto_selection_exact_bytes_and_withdrawal(self):
        signals = [
            signal(check="test_rows", output="1 passed"),
            signal(check="test_schema", actual="CSV", expected="XML"),
            signal(check="test_third", output="2 passed"),
            signal(conditions="other", check="test_bench", output="3 passed"),
            signal(hypothesis="Версия не доказана", depends_on=["rows"]),
        ]
        raw = self.receipt(signals)
        self.assertEqual([c["auto_eligible"] for c in self.preview(raw)["candidates"]],
                         [True, True, False, False, False])
        self.assertFalse(self.save(raw + b" ", auto_types=["test"])["recorded"])
        saved = self.save(raw, auto_types=["test"])
        self.assertTrue(saved["recorded"])
        self.assertEqual(len(saved["published"]), 1)
        evidence = self.store.handoff(self.key)["evidence"][-1]
        self.assertEqual(evidence["claim"], "rows")
        self.assertEqual(evidence["sha256"], sha256(raw).hexdigest())
        self.assertEqual(saved["published"], [evidence["id"]])
        supported_at = self.rev
        self.publish({"kind": "withdraw", "target": evidence["id"], "reason": "Смешаны входы"})
        self.assertFalse(self.save(raw, auto_types=["test"])["recorded"])
        self.assertEqual(self.store.handoff(self.key)["claims"][1]["state"], "proposed")
        self.assertEqual(self.store.handoff(self.key, revision=supported_at)["claims"][1]["state"], "supported")

    def test_mixed_results_cannot_silently_admit_just_the_positive_result(self):
        raw = self.receipt([signal(check="test_rows", output="1 passed"),
                            signal(check="test_rows", output="1 failed")])
        preview = self.save(raw, auto_types=["test"])
        self.assertFalse(preview["recorded"])
        self.assertTrue(all(c["auto_blocked"] == "mixed_outcomes" for c in preview["candidates"]))
        self.assertTrue(all(c["impact"]["if_all_accepted"] == "contested" for c in preview["candidates"]))
        self.save(raw, accept=preview["digest"])
        self.assertEqual(self.store.handoff(self.key)["claims"][1]["state"], "contested")

    def test_withdrawn_duplicate_does_not_turn_mixed_report_into_a_pass(self):
        raw = self.receipt([signal(check="test_rows", output="1 passed"),
                            signal(check="test_rows", output="1 failed")])
        negative = self.preview(raw)["candidates"][1]["entries"][0]
        self.publish(negative)
        self.publish({"kind": "withdraw", "target": negative["id"], "reason": "Противоречивый отчёт"})
        before = self.store.audit()
        retry = self.save(raw, auto_types=["test"])
        self.assertEqual(retry["skipped"], [{"signal": 1, "reason": "duplicate"}])
        self.assertEqual(retry["candidates"][0]["auto_blocked"], "mixed_outcomes")
        self.assertFalse(retry["recorded"])
        self.assertEqual(self.store.audit(), before)
        self.assertEqual(self.store.handoff(self.key)["claims"][1]["state"], "proposed")

    def test_filtered_lines_do_not_authorize_remainder_of_sensitive_report(self):
        raw = self.receipt([signal(check="test_rows", output="1 passed"),
                            signal(check="test_rows", output="secret=" + "demo" * 8 + "\n1 failed")])
        result = self.save(raw, auto_types=["test"])
        self.assertFalse(result["recorded"])
        self.assertEqual(result["candidates"][0]["auto_blocked"], "sensitive_report")
        self.assertNotIn("demo", canonical(result))

    def test_skipped_criterion_still_blocks_auto_for_that_target(self):
        rows = [signal(check="test_schema", actual="XML", expected="XML"),
                signal(check="test_schema", actual="CSV", expected="JSON"),
                signal(check="test_schema", output="1 failed"),
                signal(check="test_rows", output="1 passed")]
        raw = self.receipt(rows)
        result = self.save(raw, auto_types=["observation"])
        self.assertFalse(result["recorded"])
        self.assertEqual([s["reason"] for s in result["skipped"]], ["changed_criterion"] * 2)
        suspect, safe = result["candidates"]
        self.assertEqual(suspect["auto_blocked"], "mixed_outcomes")
        self.assertTrue(safe["auto_eligible"])
        self.assertEqual(self.store.handoff(self.key)["claims"][2]["state"], "proposed")
        self.assertTrue(self.save(raw, auto_types=["test"])["recorded"])
        self.assertEqual(self.store.handoff(self.key)["claims"][2]["state"], "proposed")

    def test_machine_criterion_cannot_be_substituted_even_by_manual_accept(self):
        raw = self.receipt([signal(check="test_schema", actual="CSV", expected="CSV"),
                            signal(check="renamed", claim="schema", actual="CSV", expected="CSV"),
                            signal(check="test_schema", output="1 passed")])
        preview = self.preview(raw)
        saved = self.save(raw, accept=preview["digest"])
        self.assertFalse(saved["recorded"])
        self.assertEqual([s["reason"] for s in saved["skipped"]], ["changed_criterion"] * 3)
        self.assertEqual(self.store.handoff(self.key)["claims"][2]["state"], "proposed")
        human = self.preview([signal(check="test_rows", actual=2, expected=2)])
        self.assertEqual(human["candidates"][0]["auto_blocked"], "review_threshold")
        self.assertIn("порог", human["candidates"][0]["warning"])
        valid = self.preview([signal(check="test_schema", actual="CSV", expected="XML")])
        self.assertEqual(valid["candidates"][0]["type"], "counterexample")

    def test_auto_does_not_change_threshold_or_rebind_with_an_unrelated_id(self):
        raw = self.receipt([signal(check="test_schema", actual="CSV", expected="CSV"),
                            signal(check="test_rows", claim="schema", output="1 passed"),
                            signal(check="new_rows", claim="rows", output="1 passed")])
        result = self.save(raw, auto_types=["test", "observation"])
        self.assertFalse(result["recorded"])
        self.assertEqual([c["auto_blocked"] for c in result["candidates"]], ["manual_binding"])
        self.assertEqual([(x["signal"], x["reason"]) for x in result["skipped"]],
                         [(0, "changed_criterion"), (1, "different_check")])
        self.assertIn("порог", result["skipped"][0]["warning"])
        self.assertIn("имя проверки", result["skipped"][1]["warning"])

    def test_dependencies_inferred_only_from_one_active_basis_per_input(self):
        self.publish({"kind": "claim", "id": "rows", "text": "Верно"},
                     {"kind": "claim", "id": "other", "text": "Ещё один вывод"},
                     {"kind": "evidence", "id": "a", "claim": "rows", "text": "Первый", "stance": "supports",
                      "source": "bench", "conditions": "linux"},
                     {"kind": "evidence", "id": "b", "claim": "other", "text": "Второй", "stance": "supports",
                      "source": "bench", "conditions": "linux"})
        signals = [signal(hypothesis="Клиент", inputs=["bench"]),
                   signal(hypothesis="Клиент", inputs=["bench"], conditions="mac")]
        self.assertEqual([s["reason"] for s in self.preview(signals)["skipped"]],
                         ["ambiguous_input", "unknown_input"])
        self.publish({"kind": "withdraw", "target": "b", "reason": "Другая проверка"})
        draft = self.preview(signals)["candidates"][0]
        self.assertEqual(draft["entries"][0]["requires"], ["rows"])
        self.assertFalse(draft["auto_eligible"])

    def test_new_targets_do_not_pick_the_first_of_two_different_contracts(self):
        measure = signal(check="time", actual=10, op="<=", expected=9)
        other = signal(check="healthy", output="1 passed")
        for changed in ({**measure, "expected": 11}, signal(check="time", output="1 passed")):
            for rows in ([measure, changed, other], [changed, measure, other]):
                preview = self.preview(rows)
                self.assertEqual([x["signal"] for x in preview["candidates"]], [2])
                self.assertEqual([s["reason"] for s in preview["skipped"]], ["ambiguous_criterion"] * 2)
        incomplete = signal(check="time", output="1 skipped", seconds=1, cost=0)
        preview = self.preview([incomplete, measure])
        self.assertEqual([c["type"] for c in preview["candidates"]], ["counterexample", "attempt"])
        self.assertEqual(preview["groups"], [{"id": 0, "signals": [0, 1]}])
        stale = {**measure, "project_version": "v0", "expected": 11}
        preview = self.preview([measure, stale])
        self.assertEqual([c["type"] for c in preview["candidates"]], ["counterexample"])
        self.assertEqual(preview["skipped"][0]["reason"], "project_version_mismatch")

    def test_early_block_does_not_replace_a_measurement_criterion(self):
        block = signal(check="latency", blocked="no bench", seconds=3, cost=0)
        measurement = signal(check="latency", actual=10, expected=9, op="<=")
        for rows in ([block, measurement], [measurement, block]):
            result = self.preview(rows)
            self.assertFalse(result["skipped"])
            self.assertEqual(result["groups"], [{"id": 0, "signals": [0, 1]}])
            problem, attempt = result["candidates"]
            self.assertEqual((problem["type"], attempt["type"]), ("counterexample", "attempt"))
            self.assertEqual(problem["claims"], attempt["entries"][0]["hypotheses"])
        rows = [block, measurement, {**measurement, "expected": 11}]
        self.assertIn("ambiguous_criterion", [s["reason"] for s in self.preview(rows)["skipped"]])
        rows = [block, measurement]
        self.save(rows, accept=self.preview(rows)["digest"])
        result = self.store.handoff(self.key)
        claim, = result["claims"]
        self.assertEqual((claim["text"], claim["state"]), ("latency <= 9", "contested"))
        self.assertEqual(result["attempts"][0]["hypotheses"], [claim["id"]])

    def test_named_dependencies_follow_the_matching_environment_in_all_permutations(self):
        from itertools import permutations

        linux = signal(check="unit", output="1 passed")
        mac = {**linux, "conditions": "mac"}
        link = signal(hypothesis="Клиент", depends_on=["unit"])
        for signals in permutations([linux, mac, link]):
            rows = list(signals)
            preview = self.preview(rows)
            self.assertFalse(preview["skipped"])
            by_index = {c["signal"]: c for c in preview["candidates"]}
            linked = by_index[rows.index(link)]["entries"][0]
            self.assertEqual(linked["requires"], by_index[rows.index(linux)]["claims"])
            group = next(group for group in preview["groups"] if rows.index(link) in group["signals"])
            self.assertEqual(group["signals"], sorted([rows.index(linux), rows.index(link)]))
        preview = self.preview([mac, link])
        self.assertEqual(preview["skipped"][0]["reason"], "scope_mismatch")
        rows = [mac, link, linux]
        self.save(rows, accept=self.preview(rows)["digest"], groups=[1])
        parent, dependent = self.store.handoff(self.key)["claims"]
        self.assertEqual((parent["scope"], dependent["requires"]), ("linux", [parent["id"]]))
        explicit = self.preview([signal(conditions="mac", hypothesis="Сравнить среды", depends_on=[parent["id"]])])
        self.assertEqual(explicit["candidates"][0]["entries"][0]["requires"], [parent["id"]])

    def test_inferred_links_see_the_whole_report_regardless_of_line_order(self):
        self.publish({"kind": "claim", "id": "rows", "text": "Счётчик", "test": "test_rows"},
                     {"kind": "claim", "id": "format", "text": "Формат", "test": "test_format"})
        first = signal(check="test_rows", output="1 passed")
        second = signal(check="test_format", output="1 passed")
        dependent = signal(source="report", hypothesis="Клиент", inputs=["ci:export"])
        for signals in ([first, dependent, second], [second, dependent, first], [first, second, dependent],
                        [dependent, first, second], [first, dependent, {**second, "output": "1 failed"}]):
            preview = self.preview(signals)
            self.assertEqual(preview["skipped"][0]["reason"], "ambiguous_input")
            self.assertEqual(len(preview["candidates"]), 2)
        forward = self.preview([dependent, first])
        self.assertEqual([item["signal"] for item in forward["candidates"]], [1, 0])
        self.assertEqual(forward["candidates"][1]["entries"][0]["requires"], ["rows"])

    def test_watch_blocks_verified_report_whose_bytes_were_changed(self):
        raw = self.receipt([signal(check="test_rows", output="1 passed")])
        folder = self.store.path.parent
        path, manifest = folder / "report.json", folder / "watch.json"
        manifest.write_text(canonical({"workspace": "lab", "sources": [
            {"kind": "file", "source": "ci:export", "path": path.name, "conditions": "linux"}]}), encoding="utf-8")
        path.write_bytes(raw)
        self.store = Store(self.store.path, actor="reviewer", watch=manifest)
        self.assertTrue(self.preview(raw)["candidates"][0]["auto_eligible"])
        path.write_bytes(raw + b" ")
        self.assertEqual(self.preview(raw)["skipped"], [{"signal": 0, "reason": "stale_source"}])
        self.assertFalse(self.save(raw, auto_types=["test"])["recorded"])
        self.assertEqual(self.store.audit()["events"], self.rev)

    def test_watch_job_does_not_confirm_a_manual_claim_for_another_platform(self):
        self.publish({"kind": "claim", "id": "linux", "text": "Linux QA check must pass",
                      "test": "verify", "scope": "linux"})
        folder = self.store.path.parent
        path, manifest = folder / "job.json", folder / "watch.json"
        commit = "b" * 40
        manifest.write_text(canonical({"workspace": "lab", "sources": [
            {"kind": "test", "source": "ci:verify", "path": path.name, "conditions": "windows",
             "commit": commit, "job": "verify"}]}), encoding="utf-8")
        path.write_text(canonical({"job": "verify", "kind": "test", "status": "passed", "commit": commit,
                                   "environment": "windows"}), encoding="utf-8")
        self.store = Store(self.store.path, actor="author", watch=manifest)
        preview = self.preview(None)
        candidate, = preview["candidates"]
        self.assertNotEqual(candidate["claims"], ["linux"])
        self.assertFalse(candidate["auto_eligible"])
        self.assertEqual(candidate["entries"][0]["scope"], "windows")
        self.save(None, accept=preview["digest"])
        self.assertEqual([c["state"] for c in self.store.handoff(self.key)["claims"]], ["proposed", "supported"])
        with self.assertRaises(ConflictError):
            self.store.finish_task(self.key, "Linux проверен", expected_revision=self.rev, conclusions=["linux"])

    def test_exact_scopes_disambiguate_checks_but_manual_binding_stays_manual(self):
        self.publish(*({"kind": "claim", "id": env, "scope": env, "text": env, "test": "verify"}
                       for env in ("linux", "windows")))
        signals = [signal(check="verify", output="1 passed"),
                   signal(check="verify", conditions="windows", output="1 failed"),
                   signal(check="verify", conditions="mac", output="1 passed", claim="linux")]
        candidates = self.preview(signals)["candidates"]
        self.assertEqual([c["claims"] for c in candidates], [["linux"], ["windows"], ["linux"]])
        self.assertFalse(candidates[-1]["auto_eligible"])
        self.assertEqual(candidates[-1]["auto_blocked"], "manual_binding")
        self.assertIn("условия", candidates[-1]["warning"].lower())

    def test_scope_filter_preserves_ambiguity_with_shared_checks_and_withdrawals(self):
        self.publish({"kind": "claim", "id": "common", "test": "verify", "text": "Общий вывод"},
                     {"kind": "claim", "id": "linux", "test": "verify", "scope": "linux", "text": "Linux"},
                     {"kind": "claim", "id": "old", "test": "previous", "scope": "linux", "text": "Прежний"},
                     {"kind": "withdraw", "target": "old", "reason": "Устаревший контракт"})
        preview = self.preview([signal(check="verify", output="1 passed"),
                                signal(check="verify", conditions="windows", output="1 passed"),
                                signal(check="previous", output="1 passed")])
        self.assertEqual([x["reason"] for x in preview["skipped"]], ["ambiguous_target", "withdrawn_target"])
        self.assertEqual([c["claims"] for c in preview["candidates"]], [["common"]])

    def test_watch_requires_same_job_and_comparable_commit_even_with_verified_archive(self):
        raw = self.receipt([signal(check="test_rows", output="1 passed")])
        folder = self.store.path.parent
        path, manifest = folder / "job.json", folder / "watch.json"
        commit = "b" * 40

        def watch(job, status):
            manifest.write_text(canonical({"workspace": "lab", "sources": [
                {"kind": "test", "source": "ci:export", "path": path.name, "conditions": "linux",
                 "commit": commit, "job": job}]}), encoding="utf-8")
            path.write_text(canonical({"job": job, "kind": "test", "status": status, "commit": commit,
                                       "environment": "linux"}), encoding="utf-8")
            self.store = Store(self.store.path, actor="reviewer", watch=manifest)

        def blocked(rows, reason):
            preview = self.save(rows, auto_types=["test"])
            self.assertFalse(preview["recorded"])
            self.assertEqual(preview["candidates"], [])
            self.assertEqual(preview["skipped"][0]["reason"], reason)

        before = self.store.audit()
        watch("test_schema", "passed")
        blocked(raw, "watch_job_mismatch")
        watch("test_rows", "passed")
        blocked(raw, "watch_identity_missing")
        blocked([signal(check="test_rows", output="1 passed", version="a" * 40)], "stale_source")
        watch("test_rows", "failed")
        blocked([signal(check="test_rows", output="1 passed", version=commit)], "watch_result_mismatch")
        self.assertEqual(self.store.audit(), before)

    def test_watched_reversion_allows_new_reading_but_never_revives_old_evidence(self):
        folder = self.store.path.parent
        path, manifest = folder / "contract", folder / "watch.json"
        manifest.write_text(canonical({"workspace": "lab", "sources": [
            {"kind": "file", "source": "ci:export", "path": path.name, "conditions": "linux"}]}), encoding="utf-8")
        self.store = Store(self.store.path, actor="author", watch=manifest)
        path.write_bytes(b"A")
        a = sha256(b"A").hexdigest()
        self.publish({"kind": "claim", "id": "rows", "test": "test_rows", "text": "Счётчик верен"},
                     {"kind": "evidence", "id": "original", "claim": "rows", "source": "ci:export",
                      "conditions": "linux", "sha256": a, "stance": "supports", "text": "Исходный замер"})
        for value in (b"B", b"A"):
            path.write_bytes(value)
            changed = self.store.scan()
            self.assertEqual(changed["affected_tasks"], 1)
            self.store.scan(confirm=changed["digest"])
            self.rev += 1
            signals = [signal(check="test_rows", output="2 passed", sha256=sha256(value).hexdigest())]
            preview = self.preview(signals)
            self.assertEqual([x["type"] for x in preview["candidates"]], ["test"])
            self.assertTrue(self.save(signals, accept=preview["digest"])["recorded"])
        packet = self.store.handoff(self.key)
        self.assertEqual([e["applicability"] for e in packet["evidence"]], ["stale", "stale", "reported"])
        self.assertEqual(packet["claims"][0]["state"], "supported")
        self.assertEqual(self.preview(signals)["skipped"], [{"signal": 0, "reason": "duplicate"}])

    def test_workspace_review_blocks_stale_source_in_another_task(self):
        self.publish({"kind": "claim", "id": "choice", "text": "тип поля"},
                     {"kind": "evidence", "id": "spec", "source": "api:orders", "claim": "choice",
                      "stance": "supports", "text": "версия", "version": "r1", "conditions": "linux"})
        args = dict(source="api:orders", version="r2", conditions="linux", reason="Смена контракта")
        preview = self.store.impact(**args)
        self.store.impact(**args, confirm=preview["digest"])
        key = self.store.create_task("Проверка", "Клиент", "Прочитать", version="v1")["id"]
        draft = suggest(self.store, key, [
            signal(source="api:orders", check="quantity", actual=1, expected=1, version=version)
            for version in ("r1", "r2")])
        self.assertEqual(draft["skipped"], [{"signal": 0, "reason": "stale_source"}])
        self.assertEqual([x["signal"] for x in draft["candidates"]], [1])

    def test_local_staleness_and_unchanged_report_confirmation(self):
        raw = self.receipt([signal(check="test_rows", output="1 passed")])
        digest = self.preview(raw)["digest"]
        with self.assertRaises(ConflictError):
            self.save(raw + b"\n", accept=digest)
        with self.assertRaises(ConflictError):
            save_suggestions(Store(self.store.path, actor="other"), self.key, raw, expected_revision=self.rev,
                             result="ok", next_step="next", accept=digest)
        self.store.verify_source(self.key, "run", expected_revision=self.rev,
                                 sha256="f" * 64, conditions="linux", reason="Отчёт заменён")
        self.rev += 1
        self.assertEqual(self.preview(raw)["skipped"], [{"signal": 0, "reason": "stale_source"}])
        with self.assertRaises(ConflictError):
            self.save(raw, accept=digest)
        with self.assertRaises(ConflictError):
            save_suggestions(self.store, self.key, raw, expected_revision=self.rev - 1, result="ok", next_step="next")
        with self.assertRaises(PermissionError):
            suggest(Store(self.store.path, scope="other"), self.key, raw)

    def test_strict_input_boundaries_and_no_command_execution(self):
        marker = self.store.path.parent / "should-not-exist"
        preview = self.preview([
            signal(source=f"touch {marker.as_posix()}", check="safety", output="1 passed"),
            signal(source=".env", check="test_secret", output="1 passed"),
            signal(check="test_secret", output="test secret=" + "demo" * 8 + "\n2 passed"),
        ])
        self.assertFalse(marker.exists())
        self.assertEqual([s["reason"] for s in preview["skipped"]], ["sensitive_input", "sensitive_input"])
        self.assertNotIn("demo", canonical(preview))
        for bad in ([], [0], [signal()] * 65, b" " * 65537, b'[{"a":1,"a":2}]',
                    [signal(check="x", actual=True, expected=1)],
                    [signal(check="x", actual=1, expected=2, op="??")],
                    [signal(check="x", output="1 passed", verified=True)],
                    [signal(check="x", output=3)], [signal(hypothesis="a", depends_on="b")],
                    [signal(check=str(i), output="1 passed") for i in range(33)]):
            with self.subTest(value=str(bad)[:70]), self.assertRaises(ValueError):
                self.preview(bad)
        with self.assertRaises(ValueError):
            self.save([signal(hypothesis="x")], auto_types=["dependency"])
        with self.assertRaises(ValueError):
            self.save([signal(hypothesis="x")], auto_types=["test"], accept="dummy")
        self.assertEqual(self.store.audit()["events"], self.rev)
