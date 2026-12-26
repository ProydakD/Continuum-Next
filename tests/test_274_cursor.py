"""Курсор адресует семантику расширенного отчёта, а не только входные данные."""
from copy import deepcopy
from hashlib import sha256
from itertools import product
from unittest import TestCase
from unittest.mock import patch

from continuum_next import planning
from continuum_next.ledger import Ledger, canonical
from continuum_next.planning_report import explain
from test_270_planning import TARGET, choose, measurement, packet, plan, policy


ERROR = "^planning snapshot changed; start with page one$"
GROUPS = ("ranked", "skipped", "attempts", "warnings", "remaining_hypotheses",
          "excluded_hypotheses", "hypothesis_states", "excluded_by_attempts",
          "skipped_as_repeat", "observations")


def rows(report):
    for group in GROUPS:
        container = report if group in report else report.get("history_effect", {})
        values = container.get(group, ())
        for item in values.items() if isinstance(values, dict) else values:
            yield group, item


def legacy_stamp(current, options):
    # Формат 2.7.2 и 2.7.3. Независим от функции digest в проверяемой сборке.
    payload = [[current, *options.get("history", [])], options.get("policy"),
               TARGET["version"], TARGET["conditions"], options["objective"],
               options.get("direct_confirmation", False),
               dict(seconds=None, cost=None, risk=None), None, options["strict"], options["compare_history"]]
    return sha256(canonical(payload).encode()).hexdigest()


class CursorContract(TestCase):
    def test_legacy_token_is_rejected_even_on_identical_first_row(self):
        current = packet()
        for objective, strict, compare in product(("score", "one_probe", "note_rank"), (False, True), (False, True)):
            for mode in ({}, dict(policy=policy()), dict(history=[]), dict(direct_confirmation=True)):
                options = dict(mode, objective=objective, strict=strict, compare_history=compare)
                first = planning.recommend(current, **TARGET, **options)
                if not mode and objective != "note_rank":
                    self.assertNotIn("snapshot", first)
                    with self.assertRaisesRegex(ValueError, "extended"):
                        planning.recommend(current, **TARGET, **options, snapshot="0" * 64)
                    continue
                self.assertRegex(first["snapshot"], "^[0-9a-f]{64}$")
                self.assertEqual(first, planning.recommend(deepcopy(current), **TARGET, **options,
                                                           snapshot=first["snapshot"]))
                for offset in (0, 1):
                    with self.subTest(goal=objective, strict=strict, compare=compare, mode=list(mode), offset=offset):
                        with self.assertRaisesRegex(ValueError, ERROR):
                            planning.recommend(current, **TARGET, **options,
                                               snapshot=legacy_stamp(current, options), offset=offset)

    def test_incompatible_cursor_fails_before_scoring(self):
        current = packet()
        with patch.object(planning, "attempt_history", side_effect=AssertionError("too late")):
            with self.assertRaisesRegex(ValueError, ERROR):
                planning.recommend(current, **TARGET, history=[], snapshot="a" * 64)

    def test_bad_cursor_and_boundaries(self):
        current = packet()
        first = choose(current)
        stamp = first["snapshot"]
        for offset in (-1, 0.1, True, False, 1.0, "0"):
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, "offset must be an integer"):
                choose(current, offset=offset, snapshot=stamp)
        with self.assertRaisesRegex(ValueError, "offset requires a snapshot"):
            choose(current, offset=1)
        for token in ("", "b" * 64, stamp[1:], stamp + "0", choose(current, strict=True)["snapshot"]):
            with self.subTest(token=token), self.assertRaisesRegex(ValueError, ERROR):
                choose(current, snapshot=token)
        total = sum(first["totals"].values())
        end = choose(current, offset=total, snapshot=stamp)
        self.assertEqual((end["next_offset"], list(rows(end))), (None, []))
        with self.assertRaisesRegex(ValueError, "offset exceeds"):
            choose(current, offset=total + 1, snapshot=stamp)

    def test_each_input_remains_bound(self):
        current = packet("now", measurement("a", "failed", status="failed"))
        donor = packet("past", measurement("b", "1"))
        stamp = choose(current, donor)["snapshot"]
        for change in (dict(max_cost=3), dict(max_seconds=7), dict(max_risk=5), dict(strict=True),
                       dict(objective="score"), dict(compare_history=True), dict(direct_confirmation=True),
                       dict(policy=policy("past") | {"scope": "other"}), dict(retry_failed=["try-failed"])):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, ERROR):
                choose(current, donor, snapshot=stamp, **change)
        with self.assertRaisesRegex(ValueError, ERROR):
            choose(current, donor | {"planning_basis": "changed"}, snapshot=stamp)
        options = dict(objective="note_rank", **TARGET)
        token = planning.recommend(current, **options)["snapshot"]
        for field in TARGET:
            with self.assertRaisesRegex(ValueError, ERROR):
                planning.recommend(current, **(options | {field: "новая версия"}), snapshot=token)

    def test_empty_and_multipage_order_across_groups(self):
        empty = Ledger().packet(dict(id="now", workspace="lab", revision=1, head="seed"))
        first = planning.recommend(empty, **TARGET, history=[])
        self.assertEqual((list(rows(first)), first["next_offset"]), ([], None))
        designs = [plan("a", id="probe-%03d" % i, text="Проба %d" % i) for i in range(310)]
        batches = [designs[i:i + 30] for i in range(0, len(designs), 30)]
        current = packet("now", *batches, measurement("a", "fail", status="failed"))
        past = packet("past", *(measurement("b", str(n)) for n in range(96)))
        # Эталон целого отчёта не предполагает заданной границы страницы.
        with patch("continuum_next.planning_report._LIMIT", 10 ** 7):
            whole = choose(current, past, compare_history=True)
        self.assertIsNone(whole["next_offset"])
        expected = list(rows(whole))
        self.assertEqual([x["id"] for x in whole["ranked"] if x["id"].startswith("probe-")],
                         [p["id"] for p in designs])
        self.assertEqual([x["attempt"] for x in whole["observations"]], ["try-fail", *[f"try-{i}" for i in range(96)]])
        seen, count = [], 0
        while True:
            page = choose(current, past, compare_history=True, snapshot=whole["snapshot"], offset=len(seen))
            self.assertLessEqual(len(canonical(page).encode()), 24576)
            self.assertEqual(page["totals"], whole["totals"])
            seen.extend(rows(page))
            count += 1
            if page["next_offset"] is None:
                break
            self.assertEqual(page["next_offset"], len(seen))
            self.assertGreater(page["next_offset"], page["offset"])
        self.assertGreaterEqual(count, 3)
        self.assertEqual(seen, expected)

    def test_warning_and_history_groups(self):
        current = packet("now", measurement("a", "1"), measurement("a", "2", hit=False))
        report = choose(current, compare_history=True)
        self.assertTrue(report["warnings"] and report["skipped"] and report["attempts"])
        for index, row in enumerate(rows(report)):
            page = choose(current, compare_history=True, snapshot=report["snapshot"], offset=index)
            self.assertEqual(next(rows(page)), row)

    def test_utf8_single_row_budget(self):
        # Одна строка на границе с учётом резерва одного знака под курсор.
        def page(text):
            value = {g: [] for g in GROUPS[:7]}
            value.update(hypothesis_states={}, ranked=[{"id": text}])
            return explain(value, [], 0, "a" * 64)
        prefix = "Ж🌍"
        extra = 24576 - 1 - len(canonical(page(prefix)).encode())
        text = prefix + "x" * extra
        self.assertEqual(len(canonical(page(text)).encode()), 24575)
        with self.assertRaisesRegex(ValueError, "one planning row exceeds"):
            page(text + "x")
