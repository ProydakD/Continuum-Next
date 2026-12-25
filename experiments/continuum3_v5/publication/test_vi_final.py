from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import json

from .vi_final import by_owner, check_authorizations, check_rounds, link_prefix
from .vi_tables import check_times, comparison
from .vi_trace import call_input, difference, task_links
from .roster import digest


def families():
    return [dict(project=f"vf-{n:02d}", n=1, model="reader",
                 a_sum=int(n >= 6), a=float(n >= 6), b_sum=0, b=0.)
            for n in range(3, 9)]


class FinalTests(TestCase):
    def test_file_bytes_and_canonical_digest_are_distinct_links(self):
        temporal = [dict(split="final", case="current", family="tree", task_sha256="file")]
        roster = {"label": dict(world="current", project="tree", task_digest="object")}
        links = dict(current=dict(family="tree", source_sha256="file", task_digest="object"))
        task_links(temporal, roster, links)
        for fields in (dict(task_digest="file"), dict(source_sha256="object"), dict(family="foreign")):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, "fingerprint"):
                task_links(temporal, roster, dict(current=dict(links["current"], **fields)))
        with self.assertRaisesRegex(ValueError, "case mismatch"):
            task_links(temporal, roster, {})

    def test_supplement_cannot_move_a_tool_to_another_receipt(self):
        step = dict(dispatch="id", receipt="paid", action="test")
        record = dict(dispatch="id", receipt="paid", tool="run_visible_tests", arguments_sha256=digest({}))
        self.assertEqual(call_input(step, record), ("run_visible_tests", digest({})))
        for fields in (dict(dispatch="other"), dict(receipt="wrong"), dict(tool="submit_patch"),
                       dict(arguments_sha256="not-hex"), dict(arguments_sha256=digest({"unexpected": 1}))):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                call_input(step, dict(record, **fields))

    def test_distinct_edits_can_produce_identical_output(self):
        step = dict(dispatch="id", receipt="paid", action="edit")
        record = dict(dispatch="id", receipt="paid", tool="replace_text")
        replacements = [("a", "b"), ("ac", "bc")]
        calls = [call_input(step, dict(record, arguments_sha256=digest(edit))) for edit in replacements]
        outputs = ["ac".replace(old, new, 1) for old, new in replacements]
        self.assertEqual(difference(calls[:1], calls[1:]), 0)
        self.assertIsNone(difference(outputs[:1], outputs[1:]))
        self.assertEqual(difference(calls, calls[:1]), 1)

    def test_paid_and_pending_steps_cannot_change(self):
        paid = dict(dispatch_id="old", sent=1, receipt="trusted")
        pending = dict(dispatch_id="new", body_sha256="frozen", sent=None)
        result = dict(pending, sent=10)
        link_prefix([paid], [pending], [paid, result], 9)
        for previous, current in ((dict(paid, receipt="changed"), result), (paid, dict(result, sent=8)),
                                  (paid, dict(result, body_sha256="new-body"))):
            with self.subTest(current=current), self.assertRaises(ValueError):
                link_prefix([paid], [pending], [previous, current], 9)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            link_prefix([paid], [pending], [paid, result, result], 9)

    def test_before_each_dispatch_count_money_for_both_roles(self):
        result = dict(price=dict(usd="0.5"), usage=dict(input_tokens=6, output_tokens=7))
        earlier = dict(dispatch_id="old", sent=1, finished=4, step=2, role="primary", result=result)
        row = dict(dispatch_id="live", sent=8, finished=9, step=3, role="replication",
                   result=result, body_sha256="wire")
        allowance = dict(dispatch="live", role="replication", at=7, body="wire", prior_confirmed=1,
                         prior_spent="0.5000", by_role_spent={"primary": "0.5"},
                         estimated_high_usd="1", input_envelope=6, max_provider_output=7)
        check_authorizations([row, earlier], [allowance], 6)
        for change in (dict(at=5), dict(at=9), dict(prior_confirmed=0), dict(estimated_high_usd="0.25"),
                       dict(body="other"), dict(input_envelope=5), dict(max_provider_output=6),
                       dict(prior_spent="0"), dict(by_role_spent={"replication": "0.5"})):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_authorizations([row, earlier], [dict(allowance, **change)], 6)
        with self.assertRaisesRegex(ValueError, "authorization"):
            check_authorizations([row, earlier], [], 6)

    def test_group_weights_not_replicate_counts(self):
        rows = families()
        groups = by_owner(reversed(rows))
        self.assertEqual(len(groups), 4)
        self.assertEqual(sum(r["n"] for r in groups), 6)
        self.assertEqual(sum(r["a"] for r in groups) / 4, .25)
        self.assertEqual(sum(r["a"] for r in rows) / 6, .5)
        self.assertEqual(groups, by_owner(rows))

    def test_missing_owner_observation_cannot_shrink_denominator(self):
        rows = families()
        rows[-1].update(a=0., a_sum=0, a_missing={"infrastructure": 1}, a_done=0)
        merged = by_owner(rows)[-1]
        self.assertEqual(merged["n"], 3)
        self.assertEqual(merged["a_done"], 2)
        self.assertEqual(merged["a"], 2/3)
        self.assertEqual(merged["a_hi"], 1.)
        with self.assertRaisesRegex(ValueError, "owner roster"):
            by_owner(rows[:-1])
        with self.assertRaisesRegex(ValueError, "owner roster"):
            by_owner(rows[:-1] + [rows[-2]])

    def test_judge_must_start_after_every_first_patch_record(self):
        clock = dict(grade_started=20, grade_finished=50, all_pinned=22, outcome_file=45,
                     rows={"f": dict(first_ns=16, first="a", grade_ns=32),
                           "s": dict(first_ns=18, first="b", grade_ns=41)})
        pins = {"f": "a", "s": "b"}
        check_times(clock, pins)
        for correction in (dict(grade_started=17), dict(all_pinned=35), dict(outcome_file=40)):
            with self.subTest(correction=correction), self.assertRaisesRegex(ValueError, "judge order"):
                check_times(dict(clock, **correction), pins)
        with self.assertRaisesRegex(ValueError, "judge order"):
            check_times(clock, {"f": "altered", "s": "b"})

    def test_same_memory_does_not_imply_same_tools_or_result(self):
        row = dict(project="p", role="reader", world="case", branch="EMPTY", body="body",
                   history="empty", patch="old", sequence=["read", "edit"], accepted=0)
        pair = comparison(row, dict(row, branch="LOCAL", sequence=["read", "test"], patch="changed", accepted=1))
        self.assertTrue(pair["same_history"] and pair["same_initial_body"])
        self.assertFalse(pair["same_patch"])
        self.assertEqual(pair["result"], "01")
        self.assertEqual(pair["first_distinct_action_or_output"], 1)
        self.assertIsNone(comparison(row, dict(row, branch="LOCAL"))["first_distinct_action_or_output"])
        self.assertEqual(comparison(row, dict(row, sequence=["read"]))["first_distinct_action_or_output"], 1)
        for field in ("project", "role", "world"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "not a VI pair"):
                comparison(row, dict(row, **{field: "different"}))

    def test_rounds_reject_unrecorded_cost_or_premature_close(self):
        rows, commands, rounds = [], [], []
        for i, phase in enumerate(("live", "resume"), 1):
            rows.append(dict(step=i-1, sent=str(i*10+1), finished=str(i*10+2), result={"price": {"usd": "0.2"}}))
            commands.append(dict(label=f"vi-final/r{i}-{phase}", started=str(i*10), finished=str(i*10+3), exit=0,
                                 command=["tool", phase, "db", "--coordinator", "--workers", "1"]))
            rounds.append(dict(round=i, worker_count=1, dispatch_start=str(i*10), dispatch_end=str(i*10+3),
                               cumulative_calls=i, cumulative_usd=f"0.{2*i}", post_check=2,
                               state={"added": 2-i}, audit=dict(records=i, same_runtime=True, ok=True)))
        state = dict(first={"primary": 1})
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for path, records in (("commands.json", commands), ("r3-commands.json", commands[:1]),
                                  ("rounds.json", rounds)):
                (directory / path).write_text(json.dumps(records), encoding="utf-8")
            check_rounds(directory, rows, state)
            for edit in (dict(cumulative_usd="0.2"), dict(post_check=1, state={"added": 0})):
                modified = [dict(rounds[0], **edit), rounds[1]]
                if "cumulative_usd" in edit:
                    modified = [rounds[0], dict(rounds[1], **edit)]
                (directory / "rounds.json").write_text(json.dumps(modified), encoding="utf-8")
                with self.subTest(edit=edit), self.assertRaises(ValueError):
                    check_rounds(directory, rows, state)
