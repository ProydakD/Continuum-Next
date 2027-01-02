"""Название JS-проверки не определяет, можно ли использовать прежний вывод."""
from pathlib import Path
import tempfile
import unittest

from continuum_next import Store


METHOD = "Rack.livePorts()"
SOURCE = "probes/network.js"
TARGET = dict(version="v9", conditions="lab")


def record(store, counter=None, *, method=METHOD, support=None, version="v9", conditions="lab"):
    task = store.create_task(method, "Check capacity", "Measure", version=version)["id"]
    store.claim_task(task, expected_revision=1)
    sample = dict(kind="evidence", claim="capacity", source=SOURCE, version="meter-2", conditions=conditions)
    entries = [
        dict(kind="claim", id="capacity", text=method + " always returns 24 ports"),
        dict(sample, id="initial", stance="supports", text=support or method + " returned 24 ports"),
    ]
    if counter is not None:
        entries.append(dict(sample, id="retest", stance="contradicts", text=counter))
    store.checkpoint_task(task, "Measure", "Review", expected_revision=2, release=False, entries=entries)
    return task


class AssertionCounter(unittest.TestCase):
    def open_store(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        return Store(root / "network.db", actor="qa", strict=True)

    def assert_contested(self, step, task):
        self.assertFalse(step["decisions"])
        self.assertEqual(step["task"]["task_id"], task)
        warning, = step["warnings"]
        self.assertIn("contested", warning["reasons"])
        self.assertEqual((warning["claim"], warning["action"], warning["basis"]["id"]),
                         ("capacity", "recheck", "retest"))

    def assert_supported(self, step, task):
        self.assertEqual(step["task"]["task_id"], task)
        self.assertFalse(step["warnings"])
        decision, = step["decisions"]
        self.assertEqual((decision["claim"], decision["action"]), ("capacity", "use"))
        self.assertEqual([row["id"] for row in decision["basis"]], ["initial"])

    def test_saved_result_blocks_independent_support_before_limiting(self):
        for check in ("assert.ok(ports.length === 23)", "assert(23 === ports.length)",
                      "assert.strict.equal(snapshot.live.ports.length, 23)", "strictEqual(23, counts[2])",
                      "assert.ok(23 === samples[1].ports.length)", "assert.ok((snapshot.live?.length ?? 0) === 23)",
                      "assert.strict.equal(23, Rack.livePorts().length)", "assert . strictEqual(23, ports.length)",
                      "ok(23 === samples[0].ports.length)", "assert.ok(ports.length === 23, 'see Rack.livePorts_()')"):
            with self.subTest(check=check):
                store = self.open_store()
                record(store)
                disputed = record(store, check)
                self.assert_contested(store.next_step(query=disputed, **TARGET), disputed)
                self.assert_contested(store.next_step(query=METHOD, target_only=True, **TARGET), disputed)
                card, = store.context(query=METHOD, for_use=True, require_origin=True,
                                      require_match=True, limit=1, **TARGET)["matches"]
                claim, = card["claims"]
                self.assertEqual((card["task_id"], claim["action"]), (disputed, "recheck"))
                self.assertIn("contested", claim["reasons"])

    def test_explicit_neighbor_in_a_check_preserves_independent_support(self):
        for check in ("assert.ok(Rack.livePorts$().length === 23)", "assert(23 === Rack.livePorts_().length)",
                      "assert.strict.equal(23, Racks.livePorts().length)", "strictEqual(Rack.idlePorts().length, 23)",
                      "strictEqual(Racks.livePorts.length, 23)", "strictEqual(Racks['livePorts'].length, 23)",
                      "assert.ok(ports[Switch.last()].length === 23)", "assert(23 === Meter.read(ports.length))",
                      'assert.strictEqual(23, Rack.livePorts_().length, "see Rack.livePorts()")',
                      'assert.ok(23 === Rack["livePorts_"]().length)'):
            with self.subTest(check=check):
                store = self.open_store()
                clean = record(store)
                other = record(store, check)
                self.assert_supported(store.next_step(query=METHOD, target_only=True, **TARGET), clean)
                self.assert_contested(store.next_step(query=other, **TARGET), other)

    def test_counter_remains_visible_at_its_own_address(self):
        for method, target in (("Rack_.livePorts()", TARGET), (METHOD, dict(TARGET, version="v8")),
                               (METHOD, dict(TARGET, conditions="field"))):
            with self.subTest(method=method, target=target):
                store = self.open_store()
                clean = record(store)
                other = record(store, "assert.ok(ports.length === 23)", method=method, **target)
                packet = store.retrieve(query=METHOD, **TARGET)
                self.assertEqual((packet["route"], packet["status"]), ("next_step", "ok"))
                self.assert_supported(packet["result"], clean)
                self.assert_contested(store.next_step(query=other, **target), other)

    def test_result_check_alone_does_not_authorize_support_by_method(self):
        for check in ("assert.ok(ports.length === 24)", "assert(24 === ports.length)",
                      "assert.strict.equal(snapshot.live.ports.length, 24)", "strictEqual(24, counts[2])"):
            with self.subTest(check=check):
                store = self.open_store()
                task = record(store, support=check)
                self.assert_supported(store.next_step(query=task, **TARGET), task)
                self.assertFalse(store.next_step(query=METHOD, target_only=True, **TARGET)["decisions"])

    def test_check_name_does_not_hide_a_method_with_the_same_name(self):
        for method in ("Receipt.equal()", "assert.equal()"):
            with self.subTest(method=method):
                store = self.open_store()
                record(store, method=method)
                disputed = record(store, "assert.equal(items.length, 9)", method=method)
                self.assert_contested(store.next_step(query=method, target_only=True, **TARGET), disputed)

    def test_optional_call_and_unrelated_equal_suffix_preserve_support(self):
        for check in ("assert.ok(23 === Meter.read?.(results.length))", "notifyEqual(ports.length, 23)"):
            with self.subTest(check=check):
                store = self.open_store()
                clean = record(store)
                other = record(store, check)
                self.assert_supported(store.next_step(query=METHOD, target_only=True, **TARGET), clean)
                self.assert_contested(store.next_step(query=other, **TARGET), other)
