"""Опровержение метода по сохранённому результату до ограничения выдачи."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project
from test_global_memory import bind


METHOD = "Invoice.exportRows()"
SOURCE = "src/invoice.cjs"
SCRIPT = b"class Invoice { static exportRows() { return this.batch.filter(row => row.active) } }\n"
TARGET = dict(query=METHOD, conditions="prod", version="v2")
STRICT = dict(**TARGET, strict=True, require_origin=True, require_match=True, explain=True)
MEMBER = "assert.equal(rows.length, 15)"


class MethodCounterevidence(unittest.TestCase):
    def open_store(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        app, home = root / "app", root / "profile"
        self.source = app / SOURCE
        self.source.parent.mkdir(parents=True)
        self.source.write_bytes(SCRIPT)
        project = resolve_project(app, home)
        self.ws = project.workspace
        spec = dict(kind="file", path=SOURCE, source=SOURCE, conditions="prod")
        manifest = json.dumps(dict(workspace=self.ws, sources=[spec])).encode()
        bind(home, project.identity, watch_sha256=sha256(manifest).hexdigest()).with_suffix(
            ".watch.json").write_bytes(manifest)
        self.store = ProjectStore(resolve_project(app, home), actor="qa", strict=True)

    def record(self, counter=None, *, support=True, **changes):
        task = self.store.create_task(METHOD, "Export all rows", "Inspect", self.ws, version="v2")["id"]
        self.store.claim_task(task, self.ws, expected_revision=1)
        # ID вывода и измерений намеренно одинаковы в разных задачах.
        sample = dict(kind="evidence", claim="count", source=SOURCE, conditions="prod",
                      sha256=sha256(SCRIPT).hexdigest())
        entries = [dict(kind="claim", id="count", text=METHOD + " always exports 16 rows from a 16-row batch")]
        if support:
            entries.append(dict(sample, id="trace0", stance="supports", text=METHOD + " produced 16 rows"))
        if counter is not None:
            entries.append(dict(sample, id="trace1", stance="contradicts", text=counter) | changes)
        self.store.checkpoint_task(task, "Inspect", "Review", self.ws, expected_revision=2,
                                   release=False, entries=entries)
        return task

    def pages(self, tasks):
        cards = []
        token = "first"
        while token:
            self.assertLess(len(cards), len(tasks))
            args = dict(STRICT, page=token, limit=1 if not cards else 5)
            page = self.store.context(workspace=self.ws, semantic=True, for_use=True, **args)
            scan = self.store.context(workspace=self.ws, semantic=True, for_use=True, full_scan=True, **args)
            self.assertEqual(page, scan)
            self.assertEqual(page, self.store.recall(include_archive=False, **args)["current"])
            self.assertTrue(page["matches"])
            self.assertLessEqual(len(page["matches"]), args["limit"])
            cards.extend(page["matches"])
            self.assertEqual(page["omitted_tasks"], len(tasks) - len(cards))
            token = page["next_page"]
        self.assertCountEqual([row["task_id"] for row in cards], tasks)
        return cards

    def step(self, target_only=False):
        args = dict(TARGET, target_only=target_only, explain=True)
        step = self.store.next_step(self.ws, **args)
        self.assertEqual(step, self.store.next_step(self.ws, full_scan=True, **args))
        return step

    def assert_warning(self, step, disputed):
        self.assertEqual(step["task"]["task_id"], disputed)
        self.assertFalse(step["decisions"])
        warning, = step["warnings"]
        self.assertEqual((warning["claim"], warning["action"]), ("count", "recheck"))
        self.assertIn("contested", warning["reasons"])
        self.assertEqual((warning["basis"]["id"], warning["basis"]["source"]), ("trace1", SOURCE))

    def test_conflict_precedes_one_or_six_supports_in_either_order(self):
        for n in (1, 6):
            for counter in ("15 rows", "assert.equal(count, 15)", MEMBER, "assert.strictEqual(rows.length, 15)",
                            "assert.equal(Invoice.exportRows().length, 15)"):
                for conflict_first in (False, True):
                    with self.subTest(supports=n, counter=counter, conflict_first=conflict_first):
                        self.open_store()
                        if conflict_first:
                            disputed = self.record(counter)
                        supports = [self.record() for _ in range(n)]
                        if not conflict_first:
                            disputed = self.record(counter)
                        self.check_ranking(disputed, supports)

    def test_counter_alone_precedes_one_or_six_supports_in_either_order(self):
        for check in (MEMBER, "assert.strictEqual(rows.length, 15)"):
            for count in (1, 6):
                for first in (False, True):
                    with self.subTest(check=check, supports=count, disputed_first=first):
                        self.open_store()
                        if first:
                            disputed = self.record(check, support=False)
                        supported = [self.record() for _ in range(count)]
                        if not first:
                            disputed = self.record(check, support=False)
                        self.check_ranking(disputed, supported)

    def test_source_and_task_ids_preserve_local_claim_scope(self):
        self.open_store()
        supported = self.record()
        disputed = self.record(MEMBER, support=False)
        for query in (disputed, SOURCE):
            step = self.store.next_step(self.ws, **dict(TARGET, query=query))
            self.assert_warning(step, disputed)
        step = self.store.next_step(self.ws, **dict(TARGET, query=supported))
        self.assertEqual(step["task"]["task_id"], supported)
        self.assertFalse(step["warnings"])
        decision, = step["decisions"]
        self.assertEqual((decision["claim"], decision["action"], decision["basis"][0]["id"]),
                         ("count", "use", "trace0"))

    def test_check_spacing_alias_and_diagnostic_do_not_erase_a_counter(self):
        for check in ("assert . strictEqual(15, files[0].rows.length)", "ok(15 === files[0].rows.length)",
                      "assert.ok(rows.length === 15, 'see: Diagnostics.trace()')"):
            with self.subTest(check=check):
                self.open_store()
                self.record()
                disputed = self.record(check, support=False)
                self.assert_warning(self.step(target_only=True), disputed)

    def test_withdrawing_only_counter_restores_independent_support_not_history(self):
        for check in (MEMBER, "15 rows"):
            with self.subTest(check=check):
                self.open_store()
                supported = self.record()
                disputed = self.record(check, support=False)
                self.store.checkpoint_task(disputed, "Review", "Inspect", self.ws, expected_revision=3,
                                           entries=[dict(kind="withdraw", target="trace1", reason="Wrong batch")])
                self.assertTrue(self.store.handoff(disputed, self.ws)["evidence"][0]["withdrawal"])
                prior = self.store.handoff(disputed, self.ws, revision=3)
                self.assertEqual(prior["claims"][0]["state"], "contested")
                observation, = prior["evidence"]
                self.assertEqual((observation["id"], observation["text"]), ("trace1", check))
                self.assertFalse(observation["withdrawal"])
                self.assert_supported(supported)

    def check_ranking(self, disputed, supports):
        def read():
            self.assertTrue(self.store.audit(self.ws, diagnostics=True)["index_ready"])
            return (self.pages([disputed, *supports]), self.step(), self.step(target_only=True),
                    self.store.retrieve(self.ws, **TARGET))

        before = self.store.audit(self.ws)
        result = read()
        self.store.rebuild_index(self.ws)
        self.assertEqual(result, read())
        self.assertEqual(before, self.store.audit(self.ws))
        cards, broad, narrow, auto = result
        claim, = cards[0]["claims"]
        self.assertEqual((claim["action"], bool(broad["decisions"]), bool(narrow["decisions"]), auto["status"]),
                         ("recheck", False, False, "blocked"))
        self.assertEqual(cards[0]["task_id"], disputed)
        self.assertIn("contested", claim["reasons"])
        self.assertTrue(all(card["claims"][0]["action"] == "use" for card in cards[1:]))
        for step in (broad, narrow):
            self.assert_warning(step, disputed)
            explanation = step["explanation"]
            self.assertEqual(cards[0]["explanation"], explanation)
            self.assertEqual((explanation["claim"], explanation["evidence"], explanation["reason"]),
                             ("count", "trace1", "contested"))
        self.assertEqual(auto["route"], "next_step")
        self.assert_warning(auto["result"], disputed)

    def test_value_check_accepts_reversed_arguments_indices_and_nested_properties(self):
        for counter in ("assert.equal(15, rows.length)", "assert.equal(counts[1], 15)",
                        "assert.equal(batches[1].length, 15)", "assert.strictEqual(report.rows.items.length, 15)"):
            with self.subTest(counter=counter):
                self.open_store()
                self.record()
                disputed = self.record(counter)
                self.assert_warning(self.step(), disputed)

    def test_result_access_does_not_name_a_method_even_if_a_variable_matches_the_owner(self):
        for arguments in ("invoice.length, 15", "15, invoice.length", "Invoice.length, 15",
                          "stock.lot.invoice.length, 15", "15, stock.lot.invoice.length",
                          "Invoice.batch.length, 15", "15, invoice.rows.length",
                          "rows?.length, 15", "rows[rows.length - 1].length, 15"):
            with self.subTest(arguments=arguments):
                self.open_store()
                self.record()
                disputed = self.record(f"assert.equal({arguments})")
                step = self.step(target_only=True)
                auto = self.store.retrieve(self.ws, **TARGET)
                self.assertEqual((step["explanation"]["reason"], auto["route"], auto["status"]),
                                 ("contested", "next_step", "blocked"))
                self.assert_warning(step, disputed)
                self.assert_warning(auto["result"], disputed)

    def test_result_access_at_another_method_does_not_displace_independent_support(self):
        for value in ("Invoice.readRows", "Receipt.exportRows", "Receipt.exportRows.length",
                      "Invoice.readRows().length", "Receipt.exportRows().length",
                      "Invoice.exportRows$().length", "Invoice._exportRows().length",
                      "Archive.readFile(invoice.length).length", "rows[Receipt.lastIndex()].length"):
            with self.subTest(value=value):
                self.open_store()
                independent = self.record()
                self.record(f"assert.equal(15, {value})")
                self.assert_supported(independent)
                auto = self.store.retrieve(self.ws, **TARGET)
                self.assertEqual((auto["route"], auto["status"]), ("next_step", "ok"))
                self.assertEqual(auto["result"]["task"]["task_id"], independent)
                self.assertEqual([row["action"] for row in auto["result"]["decisions"]], ["use"])

    def assert_supported(self, task):
        step = self.step(target_only=True)
        self.assertEqual(step["task"]["task_id"], task)
        self.assertFalse(step["warnings"])
        decision, = step["decisions"]
        self.assertEqual((decision["claim"], decision["action"], decision["basis"][0]["id"]),
                         ("count", "use", "trace0"))

    def test_other_method_path_or_pair_cannot_displace_independent_support(self):
        self.open_store()
        independent = self.record()
        self.assert_supported(independent)
        for method in ("Receipt.exportRows()", "Invoice.exportRows$()", "Invoice._exportRows()",
                       "Archive.readFile(rows.length)"):
            with self.subTest(method=method):
                self.record(f"assert.equal({method}.length, 15)")
                self.assert_supported(independent)
        for changes in (dict(source="src/other.cjs"), dict(project_version="v1"), dict(conditions="staging")):
            with self.subTest(changes=changes):
                self.record(MEMBER, **changes)
                self.assert_supported(independent)

    def test_withdrawal_restores_use_only_while_watched_support_is_current(self):
        self.open_store()
        task = self.record(MEMBER)
        self.assert_warning(self.step(), task)
        self.store.checkpoint_task(task, "Review", "Inspect", self.ws, expected_revision=3,
                                   entries=[dict(kind="withdraw", target="trace1", reason="Wrong batch")])
        self.assert_supported(task)
        self.source.write_bytes(b"// changed\n" + SCRIPT)
        stale = self.step()
        self.assertFalse(stale["decisions"])
        warning, = stale["warnings"]
        self.assertIn("stale", warning["reasons"])
        self.assertEqual(warning["basis"]["id"], "trace0")
