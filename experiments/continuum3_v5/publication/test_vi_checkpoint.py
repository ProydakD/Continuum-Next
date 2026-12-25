from unittest import TestCase

from .roster import digest
from .vi_checkpoint import check_commands, check_sequence, validate_chains

APPROVAL = "2026-12-25T07:08:15+00:00"


def request(name, second, role="primary"):
    return dict(study="VI", role=role, state="terminal", response=name, receipt="receipt-" + name, step=0,
                phase="work", attempt=1, sent=f"2026-12-25T07:08:{second:02d}+00:00",
                finished=f"2026-12-25T07:08:{second + 2:02d}+00:00")


def prefix():
    base = dict(project="p", world="case", branch="SQL", role="primary", repeat=0)
    label = digest(list(base.values()))
    steps, actions = [], {}
    parent, patch = None, digest({})
    for i in range(4):
        identity = dict(base, study="VI", step=i)
        key = digest(["frozen", identity, "reader"])
        ref = f"{key}:step-{i}:try-1"
        row = dict(identity, parent=parent, requested_model="reader", assignment_id=key, dispatch_id=ref,
                   body_sha256="input", phase="work", attempt=1, prepared=10 * i)
        if i < 3:
            row.update(sent=10 * i + 1, finished=10 * i + 2, wire_sha256="input", receipt="paid")
            actions[ref] = dict(input_sha256=patch, receipt_sha256="paid", label=label, step=i,
                                action="read", patch_sha256=patch)
        else:
            row.update(state="prepared", sent=None, finished=None, wire_sha256=None)
        parent = ref
        steps.append(row)
    return {label: {"body_hash": "input"}}, steps[:3], steps[3:], actions, dict(at=50, series="frozen")


class ContinuationTests(TestCase):
    def test_prepared_transition_is_bound_to_the_paid_prefix(self):
        roster, done, pending, actions, state = prefix()
        validate_chains(roster, done[::-1], pending, actions, state)
        for change in (dict(parent=None), dict(prepared=1), dict(sent=40), dict(wire_sha256="sent"),
                       dict(study="III"), dict(requested_model="another")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_chains(roster, done, [dict(pending[0], **change)], actions, state)
        with self.assertRaisesRegex(ValueError, "repeated"):
            validate_chains(roster, done + done, pending, actions, state)

    def test_edit_is_not_a_submission_and_patch_chain_cannot_be_replaced(self):
        roster, done, pending, actions, state = prefix()
        action = actions[done[1]["dispatch_id"]]
        action["action"] = "edit"
        validate_chains(roster, done, pending, actions, state)
        for change in (dict(action="submit"), dict(patch_sha256="changed"), dict(receipt_sha256="unknown")):
            saved = action.copy()
            action.update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "tool chain"):
                validate_chains(roster, done, pending, actions, state)
            action.update(saved)

    def test_orders_all_roles_together_by_send_time(self):
        calls = [request("b", 18, "replication"), request("a", 16)]
        status = check_sequence(calls, APPROVAL)
        self.assertEqual(status["calls"], 2)
        self.assertEqual(status["first"], {"primary": 1, "replication": 1})
        self.assertEqual(status["last_finished"], calls[0]["finished"])

    def test_disallows_overlap_including_between_readers(self):
        for role in ("primary", "replication"):
            with self.subTest(role=role), self.assertRaisesRegex(ValueError, "overlapping"):
                check_sequence([request("a", 16), request("b", 17, role)], APPROVAL)
        with self.assertRaisesRegex(ValueError, "unapproved"):
            check_sequence([request("a", 14)], APPROVAL)

    def test_unrelated_or_incomplete_rows_are_not_part_of_the_exception(self):
        for change in (dict(study="III"), dict(role="other"), dict(attempt=2),
                       dict(state="prepared"), dict(response=None), dict(response="a"),
                       dict(receipt="receipt-a"), dict(receipt=None)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_sequence([request("a", 16), dict(request("b", 20), **change)], APPROVAL)

    def test_stop_without_fourth_request(self):
        calls, log = [], []
        for i, phase in enumerate(("live", "resume", "resume")):
            call = dict(request(str(i), 17 + 3 * i), step=i)
            calls.append(call)
            args = ["transport", phase, "$R/.work/t5/network/vi-final/queue.sqlite",
                    "--coordinator", "--workers", "1"]
            log.append(dict(label=f"vi-final/r{i + 1}-{phase}", command=args, exit=0,
                            started=call["sent"], finished=call["finished"]))
        at = "2026-12-25T07:09:00+00:00"
        state = dict(approved=APPROVAL, at=at)
        for label in ("vi-final/network-r4", "continuation/vi-serial"):
            log.append(dict(label=label, command=[], exit=1, started=at, finished=at, outcome="coordinator_hold"))
        check_commands(log, calls, state)
        for mutation in (dict(exit=0), dict(command=log[0]["command"]), dict(started=APPROVAL)):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                check_commands(log[:3] + [dict(log[3], **mutation), log[4]], calls, state)

    def test_pacing_and_approval_do_not_follow_from_timestamps_alone(self):
        at = "2026-12-25T07:09:00+00:00"
        state = dict(approved=APPROVAL, at=at)
        entries = [dict(label=f"vi-final/r{i}-{phase}", command=["--coordinator", "--workers", "2"], exit=0)
                   for i, phase in enumerate(("live", "resume", "resume"), 1)]
        for label in ("vi-final/network-r4", "continuation/vi-serial"):
            entries.append(dict(label=label, command=[], exit=1, outcome="coordinator_hold"))
        with self.assertRaisesRegex(ValueError, "VI dispatch command"):
            check_commands(entries, [request("a", 16)], state)
