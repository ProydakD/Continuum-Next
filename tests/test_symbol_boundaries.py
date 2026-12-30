"""Поиск JS/TS-методов по целому имени и свидетельству этого метода."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from continuum_next import Store, embeddings, search_index
from test_261_search import TARGET, observation
from test_search_embeddings import FixtureEncoder


class SymbolBoundaries(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.store = Store(self.root / "symbols.db", actor="qa")

    def record(self, title, *entries, text="Main result"):
        key = self.store.create_task(title, "Review", "Inspect", version=TARGET["version"])["id"]
        self.store.claim_task(key, expected_revision=1)
        self.store.checkpoint_task(key, "Check", "Saved", expected_revision=2, release=False, entries=[
            dict(kind="claim", id="result", text=text), *(entries or [observation()])])
        return key

    def context(self, query, semantic=True):
        args = dict(query=query, **TARGET, semantic=semantic, strict=True, for_use=True, require_match=True,
                    require_origin=True)
        result = self.store.context(**args)
        self.assertEqual(result, self.store.context(full_scan=True, **args))
        return result

    def step(self, query, case_sensitive=True):
        args = dict(query=query, **TARGET, case_sensitive=case_sensitive)
        result = self.store.next_step(**args)
        self.assertEqual(result, self.store.next_step(full_scan=True, **args))
        return result

    def check_symbol(self, query, expected, *, case_sensitive=True):
        ctx = self.context(query)
        self.assertEqual(ctx["omitted_tasks"], 0)
        self.assertEqual([row["task_id"] for row in ctx["matches"]], [expected] if expected else [])
        step = self.step(query, case_sensitive)
        if expected:
            self.assertEqual(step["task"]["task_id"], expected)
            self.assertEqual([item["claim"] for item in step["decisions"]], ["result"])
        else:
            self.assertEqual(ctx["match_status"], "insufficient")
            self.assertIsNone(step["task"])
            self.assertFalse(step["decisions"])

    def test_components_in_both_orders_and_missing_target(self):
        for i, neighbor in enumerate(("$Desk.send", "_Desk.send", "Desk_.send", "Desk$.send", "Desk._send",
                                      "Desk.$send", "Desk.send_", "Desk.send$", "Desk.se$nd")):
            for reverse in (False, True):
                prefix = f"api{i}{int(reverse)}."
                pair = [prefix + "Desk.send", prefix + neighbor]
                if reverse:
                    pair.reverse()
                with self.subTest(first=pair[0], second=pair[1]):
                    first = self.record(pair[0] + "()")
                    self.check_symbol(pair[1] + "?", None)
                    second = self.record(pair[1] + "()")
                    for ending in ("", "?", "()"):
                        self.check_symbol(pair[0] + ending, first)
                        self.check_symbol(pair[1] + ending, second, case_sensitive=False)

    def test_variant_preserves_each_boundary_and_one_mention(self):
        target = self.record("_Desk$.fetch_price$()")
        self.record("_Desk$.save_price$ and Backup.fetchPrice$")
        self.record("_Desk$.fetchPrice()")
        self.record("Desk$.fetchPrice$()")
        query = "_Desk$.fetchPrice$"
        self.check_symbol(query, target)
        self.assertFalse(self.context(query, semantic=False)["matches"])
        self.check_symbol("_Desk$.fetchPrice_()", None)
        self.check_symbol("Backup.save_price$?", None)

    def test_vector_cannot_substitute_neighbor(self):
        self.record("doctor.notify$()")
        self.store = Store(self.store.path, encoder_dir=self.root, create=False)
        encoder = FixtureEncoder("controlled")
        with patch.object(embeddings, "load", return_value=encoder):
            self.store.rebuild_index()
            self.assertTrue(self.context("clinic")["matches"])
            encoder.calls.clear()
            self.check_symbol("doctor.notify()", None)
            self.check_symbol("doctor.notify_?", None)
            self.assertFalse(encoder.calls)

    def test_literal_source_precedes_bare_name_and_text(self):
        symbol = "_Desk.send$"
        task = self.record("Metadata", observation(symbol + "()", env="test"),
                           observation(symbol, key="bare"), observation(key="other", text=symbol))
        self.record(symbol + "()")
        call = self.step(symbol + "()")
        self.assertEqual(call["task"]["task_id"], task)
        self.assertFalse(call["decisions"])
        self.assertEqual(call["warnings"][0]["basis"]["source"], symbol + "()")
        self.assertEqual(self.step(symbol + "?")["decisions"][0]["basis"][0]["id"], "bare")
        self.assertEqual(self.context(symbol + "()")["matches"][0]["task_id"], task)

    def test_return_value_property_is_not_another_method(self):
        symbol = "Orders.enqueue"
        task = self.record(symbol + "()", observation("orders.ts"), text="typeof value.then = function")
        self.record(symbol + "$()", observation("orders.ts"), text="typeof value.then = undefined")
        self.check_symbol(symbol, task)
        self.assertEqual(self.context(symbol)["matches"][0]["claims"][0]["action"], "use")

    def test_exact_mention_precedes_variant(self):
        symbol = "Desk$.fetchPrice$"
        self.record(symbol, observation(env="test", text=symbol),
                    observation(key="other", text="Desk$.fetch_price$"))
        self.assertFalse(self.step(symbol)["decisions"])
        self.assertEqual(self.context(symbol)["matches"][0]["claims"][0]["action"], "recheck")

    def test_neighbor_in_same_task_cannot_supply_an_observation_or_claim(self):
        self.record("Ledger.flush()", observation(env="test", text="Ledger.flush()"),
                    observation(key="sibling", text="Ledger.flush$()"),
                    dict(kind="claim", id="other", text="Neighbor result"),
                    observation(key="adjacent", claim="other", text="Ledger.flush_()"))
        for query, expected in (("Ledger.flush()", []), ("Ledger.flush$?", ["result"]),
                                ("Ledger.flush_", ["other"])):
            with self.subTest(query=query):
                step = self.step(query)
                self.assertEqual([d["claim"] for d in step["decisions"]], expected)
                claims = self.context(query)["matches"][0]["claims"]
                self.assertEqual([c["id"] for c in claims if c["action"] == "use"], expected)

    def test_title_does_not_bind_neighbor_only_evidence(self):
        self.record("Cache.flush()", observation(text="Cache.flush$()"))
        self.assertFalse(self.step("Cache.flush")["decisions"])
        self.assertFalse([c for row in self.context("Cache.flush")["matches"]
                          for c in row["claims"] if c["action"] == "use"])
        self.assertTrue(self.step("Cache.flush$")["decisions"])

    def test_previous_index_reads_journal_until_rebuild(self):
        with patch.object(search_index, "_COMPLETE", ":complete:v7"):
            target = self.record("a.$()")
            self.record("a._()")
        before = self.store.audit()
        self.assertFalse(self.store.audit(diagnostics=True)["index_ready"])
        self.check_symbol("a.$", target)
        self.assertEqual(self.store.audit(), before)
        self.store.rebuild_index()
        self.assertTrue(self.store.audit(diagnostics=True)["index_ready"])
        self.check_symbol("a.$", target)
        self.assertEqual(self.store.audit(), before)

    def test_unicode_continuations_belong_to_their_owner_or_member(self):
        for i, suffix in enumerate(("\u0308", "\u093e", "\u203f", "\u00b7", "\u200c", "\u200d", "\U000E0100")):
            owner = f"Stock{i}"
            plain = f"{owner}.send"
            for name in (owner + suffix + ".send", plain + suffix, f"{owner}.se{suffix}nd"):
                with self.subTest(name=ascii(name)):
                    key = self.record(name + "()")
                    self.check_symbol(plain + "()", None)
                    self.check_symbol(name + "?", key)
            key = self.record(plain)
            self.check_symbol(plain, key)

    def test_unqualified_call_preserves_both_edges_and_rejects_vector_neighbor(self):
        for i, edge in enumerate(("$", "_", "\u0301", "\u200c", "\u200d", "\u00b7")):
            bare = f"emitInvoice{i}"
            marked = bare + edge
            names = (bare, marked) if i % 2 else (marked, bare)
            with self.subTest(edge=ascii(edge)):
                first = self.record(names[0] + "()")
                self.check_symbol(names[1] + "()", None)
                second = self.record(names[1] + "()")
                for ending in ("", "?", "()"):
                    self.check_symbol(names[0] + ending, first)
                    self.check_symbol(names[1] + ending, second)
        self.record("clinic$()")
        self.store = Store(self.store.path, encoder_dir=self.root, create=False)
        with patch.object(embeddings, "load", side_effect=AssertionError):
            self.check_symbol("doctor()", None)
            self.check_symbol("clinic()", None)

    def test_unqualified_call_binds_its_direct_measurement(self):
        self.record("pullPrices()", observation(env="staging", text="pull_prices()"),
                    observation(key="other", text="pullPrices$()"))
        for name in ("pullPrices", "pull_prices", "pullPrices()"):
            self.assertFalse(self.step(name)["decisions"])
            self.assertEqual(self.context(name)["matches"][0]["claims"][0]["action"], "recheck")
        self.assertEqual(self.step("pullPrices$()")["decisions"][0]["basis"][0]["id"], "other")
        only = self.record("postInvoice()", observation(text="postInvoice_()"))
        self.assertEqual(self.step("postInvoice()")["task"]["task_id"], only)
        self.assertFalse(self.step("postInvoice()")["decisions"])
        self.record("syncInvoice()", observation(text="syncInvoice\u0301"))
        self.assertFalse(self.step("syncInvoice()")["decisions"])

    def test_only_explicit_case_folding_authorizes_a_case_neighbor(self):
        wrong = self.record("Report.sendLine()")
        for query in ("report.sendLine()", "sendline()"):
            self.assertFalse(self.step(query)["decisions"])
            self.assertEqual(self.context(query)["matches"][0]["claims"][0]["action"], "recheck")
            folded = self.step(query, case_sensitive=False)
            self.assertEqual(folded["task"]["task_id"], wrong)
            self.assertEqual(folded["decisions"][0]["action"], "use")
        right = self.record("report.sendLine()")
        self.assertEqual(self.step("report.sendLine()")["task"]["task_id"], right)

    def test_projection_with_shortened_unicode_names_falls_back_to_journal(self):
        with patch.object(search_index, "_COMPLETE", ":complete:v8"):
            target = self.record("Quota.raiseLimit\u200d()")
        self.assertFalse(self.store.audit(diagnostics=True)["index_ready"])
        self.check_symbol("Quota.raiseLimit()", None)
        self.check_symbol("Quota.raiseLimit\u200d", target)
        self.store.rebuild_index()
        self.assertTrue(self.store.audit(diagnostics=True)["index_ready"])
        self.check_symbol("Quota.raiseLimit\u200d", target)

    def test_file_name_and_directory_are_not_function_measurements(self):
        for i, template in enumerate(("lib/{}.cjs", r"ui\{}.ts", "{}/main.js", "src/{}", "{}.js", "src/a.{}")):
            for j, generic in enumerate((True, False)):
                symbol = f"paintItem{i}{j}"
                other = symbol + "$()"
                source = template.format(symbol)
                marker = "Observed" if generic else other + " returned blue"
                with self.subTest(source=source, generic=generic):
                    key = self.record(other, observation(source, text=marker), text=other + " returns blue")
                    self.check_symbol(symbol + "()", None)
                    self.check_symbol(other, key)
                    self.assertEqual(self.step(source)["decisions"][0]["basis"][0]["source"], source)
        self.assertFalse(self.step("cjs()")["decisions"])

    def test_function_mention_is_not_an_owner_or_an_embedded_path(self):
        key = self.record("updatePrice.refresh()", observation(text="Measured in lib/updatePrice.mjs"))
        self.check_symbol("updatePrice()", None)
        self.check_symbol("updatePrice.refresh()", key)
        self.check_symbol("refresh()", key)
        bare = self.record("updatePrice.", observation("updatePrice.js"))
        self.check_symbol("updatePrice()", bare)

    def test_comparative_measurement_belongs_to_the_named_claim(self):
        for prefix in ("", "Shipment."):
            for i, edge in enumerate(("$", "_", "\u0301", "\u200d")):
                plain = f"{prefix}printLabel{i}()"
                marked = f"{prefix}printLabel{i}{edge}()"
                with self.subTest(plain=plain, marked=marked):
                    comparison = f"{plain} gave red, {marked} gave blue"
                    key = self.record(marked, observation(text=comparison), text=marked + " returns blue")
                    for query, usable in ((plain, False), (marked, True)):
                        step = self.step(query)
                        self.assertEqual(step["task"]["task_id"], key)
                        self.assertEqual(bool(step["decisions"]), usable)
                        card = self.context(query)["matches"][0]
                        self.assertEqual(card["claims"][0]["action"] == "use", usable)
                        self.assertEqual("text" in card["claims"][0], usable)

    def test_private_method_is_distinct_from_public_in_both_directions(self):
        private, public = "Canvas.#renderFrame", "Canvas.renderFrame"
        target = self.record(private + "()")
        self.check_symbol(public + "()", None)
        self.check_symbol(private, target)
        self.check_symbol("renderFrame()", None)
        self.check_symbol("#renderFrame()", target)
        other = self.record(public)
        self.check_symbol(private + "()", target)
        self.check_symbol(public + "?", other)
        self.check_symbol("Canvas.#render_frame", target)

    def test_short_name_in_a_comparison_cannot_transfer_the_claim_to_another_method(self):
        for i, edge in enumerate(("$", "_", "\u0301", "\u200d")):
            owner = f"LabelPrinter{i}."
            short = f"drawBox{i}"
            other = short + edge
            if i % 2:
                short, other = other, short
            primary = owner + short + "()"
            neighbor = owner + other + "()"
            comparison = f"{short}() gave red, {neighbor} gave blue"
            with self.subTest(primary=primary, neighbor=neighbor):
                key = self.record(primary, observation(text=comparison), text=short + "() returns red")
                for query in (primary, short + "()"):
                    self.check_symbol(query, key)
                self.assertFalse(self.step(neighbor)["decisions"])
                self.assertFalse([c for row in self.context(neighbor)["matches"]
                                  for c in row["claims"] if c["action"] == "use"])

    def test_short_name_needs_a_full_address_in_the_same_claim_or_title(self):
        target = self.record("Accounting.readTotal()", observation(text="read_total()"), text="readTotal() result")
        self.record("Accounting.readTotal()", observation(text="readTotal$()"), text="readTotal() result")
        self.record("Accounting", observation(text="readTotal()"), text="readTotal() result")
        self.assertEqual(self.step("Accounting.readTotal")["task"]["task_id"], target)
        cards = self.context("Accounting.readTotal")["matches"]
        self.assertEqual(len(cards), 2)
        self.assertEqual([row["claims"][0]["action"] for row in cards], ["use", "recheck"])
        self.check_symbol("Billing.readTotal()", None)

    def test_exact_evidence_accepts_a_label_but_not_a_different_owner(self):
        symbol = "Rating.readScore()"
        alias = "Rating.read_score"
        for label in ("checked-" + alias, "result:" + symbol, "BackupRating.readScore()", "Rating.readScore$()"):
            self.record("Rating", observation(text=symbol), text=label)
        cards = self.context(symbol)["matches"]
        allowed = [row["text"] for card in cards for row in card["claims"] if row["action"] == "use"]
        self.assertCountEqual(allowed, ["checked-" + alias, "result:" + symbol])
        self.assertIn(self.step(symbol)["decisions"][0]["text"], allowed)

    def test_qualified_directory_and_file_are_not_evidence_of_a_call(self):
        for i, template in enumerate(("pkg/{}/script.js", r"lib\{}\page.ts", "src/{}")):
            bare = f"Document{i}.resize"
            source = template.format(bare)
            task = self.record(bare + "$()", observation(source, text="Run from " + source))
            self.assertFalse(self.step(bare + "()")["decisions"])
            self.assertFalse([c for row in self.context(bare + "()")["matches"]
                              for c in row["claims"] if c["action"] == "use"])
            self.check_symbol(bare + "$()", task)
            self.assertEqual(self.step(source)["decisions"][0]["basis"][0]["source"], source)

    def test_short_measurements_of_one_claim_keep_their_own_conditions(self):
        task = self.record("Inspector.postResult()", observation(text="postResult()", env="staging"),
                           observation(key="other", text="postResult$()"))
        self.assertFalse(self.step("Inspector.postResult()")["decisions"])
        self.assertEqual(self.context("Inspector.postResult()")["matches"][0]["claims"][0]["action"], "recheck")
        self.assertEqual(self.step("postResult$()")["task"]["task_id"], task)
        self.assertEqual(self.step("postResult$()")["decisions"][0]["basis"][0]["id"], "other")

    def test_slash_inside_expression_does_not_hide_the_measured_method(self):
        for i, suffix in enumerate(("('path/to/file')", r"('path\\to\\file')", "().match(/ok/)", "()/*ok*/")):
            method = f"Reader{i}.readFlag"
            measured = method + "$"
            with self.subTest(suffix=suffix):
                task = self.record(method + "()", observation(text=measured + suffix))
                self.assertFalse(self.step(method)["decisions"])
                self.assertFalse([c for row in self.context(method)["matches"]
                                  for c in row["claims"] if c["action"] == "use"])
                self.check_symbol(measured + "()", task)

    def test_nested_call_exposes_a_newer_conflict(self):
        for i, wrapper in enumerate(("assert.equal", "verify")):
            method = f"Job{i}.readFlag()"
            with self.subTest(wrapper=wrapper):
                self.record(method, observation(text=method + " === 'ok'"))
                nested = f"{wrapper}({method}, "
                key = self.record(method, observation(text=nested + "'ok')"),
                                  observation(key="other", text=nested + "'error')", stance="contradicts"))
                step = self.step(method)
                self.assertEqual(step["task"]["task_id"], key)
                self.assertFalse(step["decisions"])
                self.assertIn("contested", step["warnings"][0]["reasons"])

    def test_check_of_a_variable_needs_an_explicit_claim(self):
        symbol = "Storage.readState()"
        check = "testTools.compare(actual, expected)"
        key = self.record("Storage.readState$()", observation(text=check), text=symbol + " returns ok")
        for text in ("Storage.readState$(actual)", "Other.readState(actual)", "Other.status()", check):
            claim = "Status" if text == check else symbol + " returns error"
            self.record(symbol, observation(text=text), text=claim)
        self.record(symbol, observation("Other.status()", text=check), text=symbol + " returns error")
        step = self.step(symbol)
        self.assertEqual(step["task"]["task_id"], key)
        self.assertEqual(step["decisions"][0]["text"], symbol + " returns ok")
        cards = self.context(symbol)["matches"]
        allowed = [row["text"] for card in cards for row in card["claims"] if row["action"] == "use"]
        self.assertEqual(allowed, [symbol + " returns ok"])

    def test_conflict_for_a_saved_value_is_independent_of_statement_punctuation(self):
        for i, expression in enumerate(("verify(actual, 'error');", "verify('error', actual) // result",
                                        "verify($value, 'error')", "verify(actual, 'error')")):
            method = f"Task{i}.readFlag()"
            claim = method + " returned ok"
            direct = "verify(" + method + ", 'ok')"
            self.record(method, observation(text=direct), text=claim)
            for primary in ("verify(actual, 'ok');", direct):
                with self.subTest(expression=expression, primary=primary):
                    key = self.record(method, observation(text=primary),
                                      observation(key="other", text=expression, stance="contradicts"), text=claim)
                    step = self.step(method)
                    self.assertEqual(step["task"]["task_id"], key)
                    self.assertFalse(step["decisions"])
                    self.assertIn("contested", step["warnings"][0]["reasons"])
                    card = self.context(method)["matches"][0]
                    self.assertEqual(card["task_id"], key)
                    self.assertEqual(card["claims"][0]["action"], "recheck")

    def test_passing_a_variable_to_another_method_does_not_confirm_a_claim(self):
        symbol = "Invoice.writeEntry()"
        for expression in ("Archive.readFile(row);", "Archive.readFile(row, options)",
                           "Archive.checkStatus(row)", "Archive.compare(actual, expected)",
                           "testCache.save(result)", "sendMessage(row, 'ok')", "Invoice.writeEntry$(row)",
                           "verify(actual, 0); Archive.readFile(row);", "notify(row); check(result, 0)",
                           "assert.equal(actual, 1); writeLog(actual)", "check state via publish(result)",
                           "Archive.readFile (row)", "Archive.readFile\t(row)", "readFile\n(row)"):
            self.record("Record", observation(text=expression), text=symbol + " verified")
        self.assertFalse(self.step(symbol)["decisions"])
        self.assertFalse([c for row in self.context(symbol)["matches"]
                          for c in row["claims"] if c["action"] == "use"])
        for expression in ("assert.strictEqual(actual, expected)", "check(result, 0)",
                           "expectEqual(0, $actual);", "verify_code(actual, 'ok')", "testSuite.checkValue(actual)",
                           "assert.strictEqual (actual, 0)"):
            with self.subTest(expression=expression):
                key = self.record("Confirmed", observation(text=expression), text=symbol + " verified")
                step = self.step(symbol)
                self.assertEqual(step["task"]["task_id"], key)
                self.assertEqual(step["decisions"][0]["text"], symbol + " verified")
