"""Опровержение метода привязано к задаче, проекции и снимку источника."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from continuum_next import Store
from continuum_next.ledger import canonical


METHOD = "Shift.weekSlots()"
CLAIM = METHOD + " always returns 7 shifts"
TARGET = dict(version="v5", conditions="office")
SOURCE = "hours.js"
CURRENT = b"export class Shift { static weekSlots() { return this.week.filter(day => day.open) } }"
PRIOR = b"// previous revision\n" + CURRENT
SHA = sha256(CURRENT).hexdigest()
OLD_SHA = sha256(PRIOR).hexdigest()
FAILURE = METHOD + " yielded 4 shifts"
CHECK = "assert.ok(days.length === 4)"


def sample(counter=None, digest=SHA, key="trace"):
    return dict(kind="evidence", id=key, source=SOURCE, conditions="office", sha256=digest, claim="days",
                stance="contradicts" if counter else "supports", text=counter or METHOD + " yielded 7 shifts")


class CounterScope(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = root / SOURCE
        self.source.write_bytes(CURRENT)
        manifest = root / "watch.json"
        spec = dict(kind="file", path=SOURCE, source=SOURCE, conditions="office")
        manifest.write_text(json.dumps(dict(workspace="lab", sources=[spec])), encoding="utf-8")
        self.store = Store(root / "ledger.sqlite", actor="writer", strict=True, watch=manifest)

    def record(self, counter=None, digest=SHA, *, extra=()):
        task = self.store.create_task(METHOD, "Business hours", "Review", version="v5")["id"]
        self.store.claim_task(task, expected_revision=1)
        self.store.checkpoint_task(task, "Initial", "Inspect", expected_revision=2, release=False, entries=[
            dict(kind="claim", id="days", text=CLAIM), sample(counter, digest), *extra])
        return task

    def assert_warning(self, step, task, reason, key="trace"):
        self.assertEqual(step["task"]["task_id"], task)
        self.assertFalse(step["decisions"])
        warning, = step["warnings"]
        self.assertEqual((warning["action"], warning["claim"], warning["reasons"]), ("recheck", "days", [reason]))
        self.assertEqual(warning["basis"], dict(id=key, source=SOURCE, revision=3))

    def assert_support(self, step, task):
        self.assertFalse(step["warnings"])
        self.assertEqual(step["task"]["task_id"], task)
        decision, = step["decisions"]
        self.assertEqual((decision["action"], decision["basis"][0]["id"]), ("use", "trace"))

    def test_only_the_counterexample_at_the_watched_digest_can_displace_support(self):
        support = self.record()
        old = self.record(FAILURE, OLD_SHA)
        before = self.store.audit()
        self.assert_warning(self.store.next_step(query=old, **TARGET), old, "stale")
        step = self.store.next_step(query=METHOD, **TARGET)
        with self.subTest(watch="current"):
            self.assert_support(step, support)

        self.source.write_bytes(PRIOR)
        delta = self.store.next_step(query=METHOD, cursor=step["cursor"], **TARGET)
        self.assertEqual(delta["delta"]["mode"], "replace")
        self.assert_warning(delta, old, "contested")
        self.assert_warning(self.store.next_step(query=support, **TARGET), support, "stale")
        self.assertEqual(self.store.audit(), before)

    def test_stale_counter_with_local_support_blocks_only_its_own_task(self):
        support = self.record()
        disputed = self.record(extra=[sample(FAILURE, OLD_SHA, "exception")])
        self.assert_warning(self.store.next_step(query=disputed, **TARGET), disputed, "stale", "exception")
        self.assert_support(self.store.next_step(query=METHOD, **TARGET), support)

    def check_counter_pair(self, *, invalidate):
        support = self.record()
        for version in ("v4", "v5"):
            with self.subTest(second_version=version):
                second = dict(sample(FAILURE, key="second"), project_version=version)
                disputed = self.record(FAILURE, SHA if invalidate else OLD_SHA, extra=[second])
                if invalidate:
                    self.store.checkpoint_task(disputed, "Inspect", "Reject", expected_revision=3, entries=[
                        dict(kind="verification", target="trace", verdict="invalidated",
                             conditions="office", reason="Wrong instrument")])
                step = self.store.next_step(query=METHOD, explain=True, **TARGET)
                if version == "v4":
                    self.assert_support(step, support)
                else:
                    self.assert_warning(step, disputed, "contested", "second")
                    self.assertEqual(step["explanation"]["evidence"], "second")

    def test_stale_counter_cannot_borrow_the_state_of_a_second_counter(self):
        self.check_counter_pair(invalidate=False)

    def test_invalidated_counter_cannot_borrow_the_state_of_a_second_counter(self):
        self.check_counter_pair(invalidate=True)

    def test_release_review_changes_only_its_projection_of_the_same_counterexample(self):
        task = self.record(CHECK)
        revised, other = (self.store.with_review_scope("release:canary:" + c * 64) for c in "ab")
        change = dict(source=SOURCE, conditions="office", sha256=OLD_SHA, reason="Rollback")
        plan = revised.impact(**change)
        revised.impact(**change, confirm=plan["digest"])
        before = self.store.audit()
        for view, reason in ((revised, "stale"), (other, "contested")):
            step = view.next_step(query=METHOD, **TARGET)
            self.assert_warning(step, task, reason)
            self.assertEqual(view.handoff(task, revision=3)["claims"][0]["state"], "contested")
        self.assertEqual(self.store.audit(), before)

    def test_budget_keeps_first_warning_and_continuation_pins_scope_and_watch(self):
        supports = [self.record() for _ in range(4)]
        disputed = self.record(CHECK)
        before = self.store.audit()
        opts = dict(query=METHOD, for_use=True, require_origin=True, strict=True, require_match=True,
                    explain=True, **TARGET)
        full = self.store.context(page="first", max_bytes=8192, **opts)
        small = self.store.context(page="first", max_bytes=2048, **opts)
        self.assertLessEqual(len(canonical(small).encode()), 2048)
        first = small["matches"][0]
        with self.subTest(budget=2048):
            self.assertEqual(first, full["matches"][0])
            claim, = first["claims"]
            self.assertEqual((claim["action"], claim["reasons"]), ("recheck", ["contested"]))
            self.assertEqual(first["task_id"], disputed)
        page = small["next_page"]
        self.assertTrue(page)
        tail = self.store.context(page=page, max_bytes=8192, **opts)
        ids = [row["task_id"] for row in small["matches"] + tail["matches"]]
        self.assertCountEqual(ids, [disputed, *supports])
        with self.assertRaisesRegex(ValueError, "restart"):
            self.store.with_review_scope("project").context(page=page, **opts)
        self.source.write_bytes(PRIOR)
        with self.assertRaisesRegex(ValueError, "restart"):
            self.store.context(page=page, **opts)
        self.assertEqual(self.store.audit(), before)

    def test_rule_origin_is_not_a_local_key_in_another_identical_task(self):
        origin, peer = self.record(), self.record()
        rule = self.store.publish_rule("hours", CLAIM, kind="constraint", scope="client", reason="Weekly support",
                                       source=SOURCE, sha256=SHA, conditions="office", project_version="v5",
                                       origin_task=origin, origin_evidence="trace", expected_revision=0)["id"]

        def challenge(task):
            self.store.checkpoint_task(task, "Inspect", "Review", expected_revision=3,
                                       entries=[sample(CHECK, key="exception")])
            return self.store.next_step(query=rule, **TARGET)

        independent = challenge(peer)
        self.assertFalse(independent["warnings"])
        self.assertEqual([row["action"] for row in independent["decisions"]], ["use"])
        blocked = challenge(origin)
        self.assertFalse(blocked["decisions"])
        warning, = blocked["warnings"]
        self.assertEqual(warning["origin_issue"], dict(task_id=origin, claim="days", reason="contested"))
        self.assertEqual(blocked["next_check"], dict(operation="review", task_id=origin, claim="days"))
