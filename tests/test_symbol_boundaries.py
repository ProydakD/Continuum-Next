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
