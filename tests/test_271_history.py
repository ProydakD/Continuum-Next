import asyncio
import importlib.util
import json
import sys
import unittest

from continuum_next.ledger import canonical
from examples.planning_session import measure, record
from test_270_interfaces import InterfaceFixture
from test_270_planning import HYPOTHESES, PRIVATE, TARGET, binding, choose, measurement, packet, plan, policy, withdraw


CONFLICT = "conflicting_observations"


def other_outcome(key, **options):
    # Поддержка A согласуется с исходом y (исключает B). Нет опровержения тезиса B.
    return measurement("b", key, hit=False, claim="a", stance="supports", **options)


def stats(answer):
    return {r["id"]: (r["hits"], r["sources"], r["estimate"]) for r in answer["ranked"]}


class ObservationTransfer(unittest.TestCase):
    def test_no_majority_vote_and_recovery_only_on_new_snapshot(self):
        readings = [measurement("b", "1"), measurement("b", "2"), other_outcome("3")]
        past = packet("past", *readings)
        current = packet(designs=[plan("a", cost=1), plan("b"), plan("c")])
        original = canonical([current, past])
        for objective in ("score", "one_probe", "note_rank"):
            with self.subTest(objective=objective):
                local = choose(packet("now", *readings), objective=objective)
                self.assertEqual((local["recommended"], local["reason"]), (None, CONFLICT))
                self.assertEqual(local["excluded_hypotheses"], [])
                answer = choose(current, past, objective=objective, compare_history=True)
                self.assertEqual((answer["recommended"], answer["warnings"]), ("read-a", []))
                self.assertEqual(stats(answer)["read-b"], (0, 0, "1/2"))
                self.assertEqual(answer["history_effect"], dict(
                    without_attempts="read-a", choice_changed=False, excluded_by_attempts=[], skipped_as_repeat=[]))
                self.assertEqual([(r["task_id"], r["task_revision"], r["attempt"], r["revision"],
                                   r["used"], r["reason"]) for r in answer["observations"]],
                                 [("past", 5, f"try-{i}", i + 2, False, CONFLICT) for i in range(1, 4)])
                self.assertNotIn(PRIVATE, canonical(answer))
        recovered = packet("past", *readings, [withdraw("try-3"), withdraw("obs-3")])
        pin = choose(current, past)["snapshot"]
        with self.assertRaisesRegex(ValueError, "snapshot"):
            choose(current, recovered, snapshot=pin)
        result = choose(current, recovered)
        self.assertEqual(stats(result)["read-b"], (2, 2, "3/4"))
        self.assertEqual(result["recommended"], "read-b")
        self.assertEqual(result["observations"][-1]["reason"], "attempt_withdrawn")
        self.assertEqual(original, canonical([current, past]))

    def test_alias_does_not_remove_other_methods_or_clean_votes_in_other_tasks(self):
        alias = plan("b", id="alias", text="Другой прибор", hypotheses=HYPOTHESES[::-1])
        opposite = other_outcome("2")
        opposite[-1].update(experiment="alias", hypotheses=HYPOTHESES[::-1])
        designs = [plan("a", text=alias["text"]), plan("b"), plan("c"), alias]
        mixed = packet("mixed", measurement("b", "1", source="meter"), opposite, measurement("a", "3"),
                       designs=designs)
        good = packet("good", measurement("b", "1", source="meter"), measurement("b", "4", source="meter"))
        miss = packet("miss", other_outcome("5"))
        # Спорное повторение meter идёт последним: не должно вытеснить чистый голос.
        mapping = policy("good", "miss", "mixed")
        mapping["bindings"].append(binding("mixed", "b") | dict(experiment="alias"))
        answer = choose(packet(), good, miss, mixed, policy=mapping, compare_history=True)
        self.assertEqual([r["reason"] for r in answer["observations"]],
                         ["duplicate_source", "counted", "counted", CONFLICT, CONFLICT, "counted"])
        self.assertEqual(stats(answer)["read-a"], (1, 1, "2/3"))
        self.assertEqual(stats(answer)["read-b"], (1, 2, "2/4"))
        self.assertEqual(answer["history_effect"]["skipped_as_repeat"], [])
        self.assertEqual(answer["recommended"], "read-a")

    def test_different_labels_and_order_with_equal_exclusions_are_not_a_conflict(self):
        alias = plan("b", id="other", text="Другой метод", hypotheses=HYPOTHESES[::-1],
                     outcomes=[dict(id="yes", excludes=["c", "a"]), dict(id="no", excludes=["b"])])
        repeat = measurement("b", "2")
        repeat[-1].update(experiment="other", outcome="yes")
        past = packet("past", measurement("b", "1"), repeat, designs=[plan(h) for h in HYPOTHESES] + [alias])
        mapping = policy("past")
        mapping["bindings"].append(binding("past", "b") | dict(experiment="other", hit=["yes"], miss=["no"]))
        answer = choose(packet(), past, policy=mapping)
        self.assertEqual(stats(answer)["read-b"], (2, 2, "3/4"))

    def test_measurement_checks_precede_conflict_detection(self):
        stale = dict(kind="verification", target="obs-2", verdict="checked", version="meter:2",
                     conditions=TARGET["conditions"], reason="Смена версии прибора")
        for extra, reason in (([withdraw("obs-2")], "evidence_withdrawn"), ([stale], "needs_revalidation"),
                              ([withdraw("try-2")], "attempt_withdrawn")):
            with self.subTest(reason=reason):
                past = packet("past", measurement("b", "1"), other_outcome("2"), extra)
                answer = choose(packet(), past)
                self.assertEqual([r["reason"] for r in answer["observations"]], ["counted", reason])
                self.assertEqual(stats(answer)["read-b"], (1, 1, "2/3"))
        for field in ("version", "conditions"):
            with self.subTest(field=field):
                changes = {field: "other"}
                designs = [plan(h) for h in HYPOTHESES] + [plan("b", id="old", **changes)]
                other = other_outcome("2")
                other[0]["project_version" if field == "version" else field] = "other"
                other[1].update(experiment="old", **changes)
                past = packet("past", measurement("b", "1"), other, designs=designs)
                mapping = policy("past")
                mapping["bindings"].append(binding("past", "b") | dict(experiment="old"))
                answer = choose(packet(), past, policy=mapping)
                self.assertEqual([r["reason"] for r in answer["observations"]], ["counted", field + "_changed"])

    def test_conflict_requires_valid_measurement_but_not_a_vote_label(self):
        first = measurement("b", "1")
        missing = measurement("b", "2", hit=False, evidence=False)
        for key in ("now", "past"):
            inputs = [packet(key, first, missing)]
            if key != "now":
                inputs.insert(0, packet())
            answer = choose(*inputs)
            self.assertEqual([r["reason"] for r in answer["observations"]], ["counted", "missing_evidence"])
            self.assertNotIn(CONFLICT, canonical(answer))
        partial = policy("past")
        partial["bindings"][-2]["miss"] = []
        answer = choose(packet(), packet("past", first, other_outcome("2")), policy=partial)
        self.assertEqual([r["reason"] for r in answer["observations"]], [CONFLICT, CONFLICT])

    def test_blocking_conflicts_keep_priority_over_observation_conflict(self):
        first = measurement("b", "1", source="same")
        for contrary, reason in ((other_outcome("2", source="same"), "source_conflict"),
                                 (measurement("b", "2", source="same", hit=False), "conflicting_evidence")):
            with self.subTest(reason=reason):
                for answer in (choose(packet(), packet("past", first, contrary)),
                               choose(packet("now", first, contrary))):
                    self.assertEqual((answer["recommended"], answer["reason"]), (None, reason))
                    self.assertEqual([r["reason"] for r in answer["observations"]], [reason, reason])
                    self.assertFalse(any(r["used"] for r in answer["observations"]))
        disputed = packet("past", first, other_outcome("2"))
        same = packet("other", other_outcome("3", source="same"))
        answer = choose(packet(), disputed, same)
        self.assertEqual((answer["recommended"], answer["reason"]), (None, "source_conflict"))
        self.assertEqual([r["reason"] for r in answer["observations"]],
                         ["source_conflict", CONFLICT, "source_conflict"])
        self.assertFalse(any(r["used"] for r in answer["observations"]))

    def test_counterexample_after_first_page_invalidates_earlier_votes(self):
        current = packet()
        readings = [measurement("b", str(i)) for i in range(90)]
        past = packet("past", *readings, other_outcome("90"))
        answer = choose(current, past, compare_history=True)
        self.assertIsNotNone(answer["next_offset"])
        self.assertNotIn("try-90", [r["attempt"] for r in answer["observations"]])
        self.assertEqual(stats(answer)["read-b"], (0, 0, "1/2"))
        found = []
        while True:
            self.assertLessEqual(len(canonical(answer).encode()), 24576)
            self.assertEqual(answer["recommended"], "read-a")
            found.extend((r["attempt"], r["reason"], r["used"]) for r in answer["observations"])
            if answer["next_offset"] is None:
                break
            self.assertGreater(answer["next_offset"], answer["offset"])
            answer = choose(current, past, snapshot=answer["snapshot"], offset=answer["next_offset"],
                            compare_history=True)
        self.assertEqual(found, [(f"try-{i}", CONFLICT, False) for i in range(91)])


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
class HistoryTransport(InterfaceFixture, unittest.TestCase):
    def test_same_conflict_through_store_cli_and_stdio(self):
        from mcp import Client, StdioServerParameters

        # Два независимых канала за south. У алиаса обратная классификация сигнала.
        (self.root / "south").write_bytes(b"1")
        rev = self.history()
        rev = record(self.db, self.old, rev, measure(self.root, "south", suffix=".again"))
        proof, trial = measure(self.root, "west")
        rev = record(self.db, self.old, rev, [proof, trial])
        policy = self.options["policy"]
        policy["bindings"].append(dict(task_id=self.old, experiment="test.west", method="read.south",
                                       hit=["off"], miss=["on"]))
        self.policy_file.write_bytes(canonical(policy).encode())
        before = self.db.get_task(self.key)
        objectives = ("score", "one_probe", "note_rank")

        async def read_mcp():
            params = StdioServerParameters(command=sys.executable, args=[*self.argv, "serve"])
            async with Client(params, mode="legacy", read_timeout_seconds=45) as client:
                return {goal: await client.call_tool("continuum_recommend",
                                                     dict(self.options, task_id=self.key, objective=goal))
                        for goal in objectives}

        replies = asyncio.run(read_mcp())
        for objective in objectives:
            with self.subTest(objective=objective):
                options = dict(self.options, objective=objective)
                answer = self.db.recommend(self.key, **options)
                proc = self.cli(options)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertFalse(replies[objective].is_error)
                self.assertEqual(json.loads(proc.stdout), answer)
                self.assertEqual(replies[objective].structured_content, answer)
                self.assertEqual([r["reason"] for r in answer["observations"]], [CONFLICT] * 3)
                self.assertEqual(answer["recommended"], "test.north")
        pin = replies["note_rank"].structured_content["snapshot"]
        record(self.db, self.old, rev, [withdraw(trial["id"]), withdraw(proof["id"])])
        with self.assertRaisesRegex(ValueError, "snapshot"):
            self.db.recommend(self.key, **self.options, snapshot=pin)
        restored = self.db.recommend(self.key, **self.options)
        self.assertEqual(restored["recommended"], "test.south")
        self.assertEqual(stats(restored)["test.south"], (2, 2, "3/4"))
        self.assertEqual(before, self.db.get_task(self.key))
