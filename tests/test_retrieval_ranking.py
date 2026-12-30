"""Поиск пригодного основания до ограничения выдачи, по индексу и по журналу."""
import asyncio
from contextlib import nullcontext
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import embeddings, search_index
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project
from test_search_embeddings import FixtureEncoder


TARGET = dict(version="build7", conditions="night")
STRICT = dict(**TARGET, strict=True, require_origin=True, require_match=True)
SOURCE = "reports/daily.csv"


def sample(key="reading", claim="load", source=SOURCE, conditions="night", **options):
    return dict(kind="evidence", id=key, source=source, claim=claim, stance="supports",
                conditions=conditions, text="Reading", sha256="7" * 64) | options


class RetrievalRanking(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        app = self.root / "app"
        app.mkdir()
        self.store = ProjectStore(resolve_project(app, self.root / "profile"), actor="qa")
        self.ws = self.store.scope

    def record(self, title, *observations, text="Measured", version="build7", related=None):
        task = self.store.create_task(title, "Review", "Compare", self.ws, version=version, related=related)["id"]
        self.store.claim_task(task, self.ws, expected_revision=1)
        self.store.checkpoint_task(task, "Check", "Report", self.ws, expected_revision=2, entries=[
            dict(kind="claim", id="load", text=text), *(observations or [sample()])])
        return task

    def first(self, query, expected, *, explain=False, claim="load", action="use"):
        request = dict(**STRICT, limit=1, **({"explain": True} if explain else {}))
        args = dict(query=query, semantic=True, for_use=True, max_bytes=12288, **request)
        indexed = self.store.context(workspace=self.ws, **args)
        self.assertEqual(indexed, self.store.context(workspace=self.ws, full_scan=True, **args))
        self.assertEqual(indexed, self.store.recall(query, include_archive=False, **request)["current"])
        card, = indexed["matches"]
        self.assertEqual(card["task_id"], expected)
        self.assertEqual(next(row["action"] for row in card["claims"] if row["id"] == claim), action)
        params = dict(query=query, **TARGET, **({"explain": True} if explain else {}))
        step = self.store.next_step(self.ws, **params)
        self.assertEqual(step, self.store.next_step(self.ws, full_scan=True, **params))
        self.assertEqual(step["task"]["task_id"], expected)
        items = step["decisions"] + step["warnings"]
        self.assertEqual(next(row["action"] for row in items if row["claim"] == claim), action)
        if explain:
            self.assertEqual(card["explanation"], step["explanation"])
            self.assertEqual(card["explanation"]["claim"], claim)
        return card, step

    def test_partial_and_semantic_match_before_exact_title_in_wrong_environment(self):
        winner = self.record("Cloud export", sample(project_version="build7"),
                             text="Payment export", version="build6")
        for number in range(10):
            self.record("Cloud export payment plan", sample(conditions="day"), text=f"Unavailable {number}")
        for query in ("Cloud export payment plan", "оплата экспорт", "cloud export"):
            with self.subTest(query=query):
                self.first(query, winner)

    def test_english_plural_in_a_question_survives_encoder_failure(self):
        project = ProjectStore(self.store.project, encoder_dir=self.root / "missing")
        for singular, plural in (("invoice", "invoices"), ("branch", "branches"), ("policy", "policies")):
            with self.subTest(plural=plural):
                chosen = self.record("Mosaic " + singular)
                self.record("Mosaic", text="Other result")
                query = f"Which {plural} apply to Mosaic?"
                self.first(query, chosen)
                with patch.object(embeddings, "load", side_effect=embeddings.EncoderError("offline")):
                    reply = project.retrieve(self.ws, query=query, **TARGET)
                self.assertEqual(reply["fallback"], "encoder_unavailable")
                row, = reply["result"]["current"]["matches"]
                self.assertEqual(row["task_id"], chosen)
                self.assertEqual(row["claims"][0]["action"], "use")
                # Единственное и множественное числа дают один голос. Для
                # второго нужен независимый термин. Адрес файла остаётся точным.
                for missing in (f"{singular} {plural} cargo", f"reports/{plural}.csv", f"Mosaic.{plural}()"):
                    result = self.store.recall(missing, include_archive=False, **STRICT)
                    self.assertFalse(result["current"]["matches"])

    def test_neighbor_claim_is_independent_but_cannot_win_a_query_about_another_claim(self):
        winner = self.record("Invoices", text="Invoice delivery")
        other = self.record("Invoice delivery", sample(conditions="day"),
                            dict(kind="claim", id="cart", text="Cart ready"),
                            sample("ready", "cart", "other.txt"), text="Invoice delivery")
        self.first("Invoice delivery", winner)
        card, _ = self.first("Cart ready", other, claim="cart", explain=True)
        self.assertEqual(card["explanation"]["evidence"], "ready")

    def test_direct_and_normalized_source_bind_the_same_observation(self):
        key = self.record("Daily", sample(conditions="day", text="Hidden sample"),
                          sample("sibling", source="other.csv"), text="Hidden claim")
        for query in (SOURCE, SOURCE.replace("/", "\\")):
            with self.subTest(query=query):
                card, step = self.first(query, key, action="recheck")
                self.assertIn("conditions_different", card["claims"][0]["reasons"])
                self.assertFalse(step["decisions"])
                self.assertNotIn("Hidden", canonical([card, step]))
        good = self.record("Daily")
        for _ in range(5):
            self.record("Daily", sample(conditions="day"))
        self.first(SOURCE.replace("/", "\\"), good)

    def test_conflict_precedes_newer_support_but_not_for_another_environment(self):
        conflict = self.record("Export", sample(), sample("counter", stance="contradicts"))
        support = self.record("Export")
        self.record("Export", sample(), sample("counter", stance="contradicts", conditions="day"))
        self.first(SOURCE, conflict, action="recheck")
        cards = self.store.recall(SOURCE, limit=2, include_archive=False, **STRICT)["current"]["matches"]
        self.assertEqual([card["task_id"] for card in cards], [conflict, support])

    def test_same_source_counterexample_can_omit_or_vary_the_method_name(self):
        symbol = "Report.saveCopy()"
        named = sample(text=symbol)
        support = self.record("Available", named, text=symbol)
        for other in (dict(conditions="day"), dict(project_version="build6"),
                      dict(source="different.csv"), dict(text="Report.saveCopy$()")):
            self.record("Other", named, sample("counter", stance="contradicts", **other), text=symbol)
        self.first(symbol, support)
        variant = "Report.save_copy()"
        for label in ("Timeout", variant):
            counter = sample("failure", stance="contradicts", text=label)
            contested = self.record("Disputed", named, counter, text=symbol)
            for query in (symbol, variant):
                with self.subTest(query=query, counter=label):
                    card, step = self.first(query, contested, explain=True, action="recheck")
                    self.assertEqual(card["explanation"]["reason"], "contested")
                    self.assertEqual(step["explanation"]["evidence"], "failure")
                    auto = self.store.retrieve(self.ws, query=query, **TARGET)
                    self.assertEqual(auto["status"], "blocked")
                    self.assertEqual(auto["result"]["task"]["task_id"], contested)
                    self.assertFalse(auto["result"]["decisions"])

    def test_case_exact_symbol_precedes_case_neighbor_and_does_not_borrow_its_basis(self):
        correct = self.record("Batch.commit()")
        self.record("Batch.Commit()")
        self.first("Batch.commit()", correct)
        isolated = self.record("Rollup.run()", sample(text="Rollup.run()", conditions="day"),
                               sample("other", text="Rollup.Run()"))
        self.first("Rollup.run()", isolated, action="recheck")
        for symbol in ("Batch.Commit()", "startRollup"):
            query = symbol.swapcase()
            if symbol == "startRollup":
                self.record(symbol)
            step = self.store.next_step(self.ws, query=query, **TARGET)
            self.assertFalse(step["decisions"])
            folded = self.store.next_step(self.ws, query=query, case_sensitive=False, **TARGET)
            self.assertTrue(folded["decisions"])

    def test_target_only_preserves_requirements_and_rejects_other_sources(self):
        samples = [sample(source="seed"), dict(kind="claim", id="report", text="Report", requires=["load"]),
                   sample("reportCheck", "report"), dict(kind="claim", id="coupon", text="Hidden coupon"),
                   sample("couponCheck", "coupon", source="other")]
        self.record("Reports", *samples)
        opts = dict(query=SOURCE, target_only=True, explain=True, **TARGET)
        reply = self.store.next_step(self.ws, **opts)
        self.assertEqual(self.store.next_step(self.ws, full_scan=True, **opts), reply)
        self.assertEqual([row["claim"] for row in reply["decisions"]], ["load", "report"])
        self.assertEqual(reply["explanation"]["claim"], "report")
        self.assertNotIn("Hidden coupon", canonical(reply))
        for flag in ("explain", "target_only"):
            with self.assertRaisesRegex(ValueError, "restart"):
                self.store.next_step(self.ws, cursor=reply["cursor"], **(opts | {flag: False}))
        missing = self.store.next_step(self.ws, **(opts | dict(query="other/daily.csv")))
        self.assertEqual(missing["match_status"], "insufficient")
        self.assertNotIn("Hidden coupon", canonical(missing))

    def test_local_vectors_contribute_candidates_but_do_not_substitute_a_measurement(self):
        good = self.record("clinic")
        self.record("clinic", sample(conditions="day"))
        self.store = ProjectStore(self.store.project, actor="reader", encoder_dir=self.root)
        with patch.object(embeddings, "load", return_value=FixtureEncoder("ranking")):
            self.store.rebuild_index(self.ws)
            card, _ = self.first("doctor", good, explain=True)
            self.assertEqual(card["explanation"]["match"], "vector")
            self.assertEqual(card["explanation"]["similarity"], 1.0)

    def test_focus_and_links_do_not_supply_a_missing_path(self):
        linked = self.record("Linked", sample(source="billing/totals.csv"), text="Billing total")
        focus = self.record("Export", sample(), text="Export result", related=[linked])

        def cards(query, require_match=True):
            args = dict(query=query, task_id=focus, workspace=self.ws, for_use=True, explain=True,
                        require_match=require_match, **TARGET)
            result = self.store.context(**args)
            self.assertEqual(result, self.store.context(**args, full_scan=True))
            found = result["matches"]
            self.assertEqual([row["task_id"] for row in found], [focus, linked])
            return found

        for path in ("missing/daily.csv", "unknown/total.txt"):
            for require_match in (False, True):
                with self.subTest(path=path, require_match=require_match):
                    rows = cards(path, require_match)
                    for row in rows:
                        self.assertEqual(row["claims"][0]["action"], "recheck")
                        self.assertEqual(row["explanation"]["match"], "different_source")
                    for text in ("Export result", "Billing total", "Reading"):
                        self.assertNotIn(text, canonical(rows))

        primary, related = cards("billing/totals.csv")
        self.assertEqual(primary["claims"][0]["action"], "recheck")
        self.assertEqual(related["claims"][0]["action"], "use")
        primary, related = cards(SOURCE)
        self.assertEqual(primary["claims"][0]["action"], "use")
        self.assertEqual(related["explanation"]["match"], "linked_context")
        self.assertEqual(related["claims"][0]["text"], "Billing total")
        self.assertEqual(related["claims"][0]["evidence"][0]["source"], "billing/totals.csv")

    def test_explicit_id_link_and_ordered_pages_with_different_budgets(self):
        focus = self.record("Payment export", sample(conditions="day"))
        linked = self.record("Linked", related=[focus])
        keys = [self.record("Payment export") for _ in range(5)]
        options = dict(query="Payment export", task_id=focus, semantic=True, for_use=True,
                       page="first", limit=1, max_bytes=2048, **STRICT)
        seen = []
        while options["page"]:
            self.assertLess(len(seen), 7)
            page = self.store.context(workspace=self.ws, **options)
            self.assertEqual(page, self.store.context(workspace=self.ws, full_scan=True, **options))
            seen.extend(card["task_id"] for card in page["matches"])
            options.update(page=page["next_page"], limit=3, max_bytes=4096)
        self.assertEqual(seen, [focus, linked, *reversed(keys)])
        self.record(focus)
        self.first(focus, focus, action="recheck")

    def test_diagnostics_hide_unusable_text_and_bind_the_cursor(self):
        self.record("Private", sample(conditions="day"))
        key = self.record("Sensitive", sample(conditions="day", text="Do not quote"), text="Do not quote")
        card, step = self.first(SOURCE, key, explain=True, action="recheck")
        self.assertEqual(card["explanation"]["reason"], "conditions_different")
        self.assertNotIn("Do not quote", canonical([card, step]))
        request = dict(query=SOURCE, limit=1, include_archive=False, **STRICT)
        first = self.store.recall(**request, explain=True, page="first")["current"]
        with self.assertRaisesRegex(ValueError, "restart"):
            self.store.recall(**request, page=first["next_page"])
        with self.assertRaisesRegex(ValueError, "explain"):
            self.store.next_step(self.ws, query=SOURCE, explain=1, **TARGET)
        cli = [sys.executable, "-B", "-X", "utf8", "-m", "continuum_next", "--db", str(self.store.path),
               "--workspace", self.ws, "--strict"]
        args = ["context", SOURCE, "--version", "build7", "--conditions", "night", "--require-match",
                "--require-origin", "--for-use", "--semantic", "--limit", "1", "--explain"]
        machine = subprocess.check_output([*cli, "--json", *args], timeout=30)
        self.assertEqual(json.loads(machine)["matches"], [card])
        human = subprocess.check_output([*cli, *args], timeout=30).decode()
        self.assertIn("conditions_different", human)
        self.assertNotIn("Do not quote", human)

    def test_irrelevant_history_does_not_require_snapshot_reads(self):
        winner = self.record("Daily")
        for n in range(20):
            self.record("Unrelated", sample(source=f"details/misc{n}.csv"))
        with patch.object(search_index, "_snapshot", wraps=search_index._snapshot) as snapshots:
            first = self.store.recall(SOURCE, include_archive=False, **STRICT)["current"]
        self.assertEqual(first["matches"][0]["task_id"], winner)
        self.assertEqual(snapshots.call_count, 1)

    def test_exact_step_sql_cost_does_not_scale_with_unrelated_terms(self):
        winner = self.record("Daily")

        def measure(conn):
            steps = 0

            def progress():
                nonlocal steps
                steps += 1
                return 0

            conn.set_progress_handler(progress, 1)
            try:
                for sensitive in (True, False):
                    step = self.store.next_step(self.ws, query=SOURCE, case_sensitive=sensitive, **TARGET)
                    self.assertEqual(step["task"]["task_id"], winner)
                    self.assertEqual(step["other_matches"], 0)
            finally:
                conn.set_progress_handler(None, 0)
            return steps

        with self.store._tx(write=True) as db, patch.object(self.store, "_tx", return_value=nullcontext(db)):
            before = measure(db)
            for n in range(20):
                self.record("Unrelated", sample(source=f"details/misc{n}.csv"))
            self.assertLess(measure(db), 2 * before)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    def test_explanation_and_target_only_over_stdio_and_cli(self):
        from mcp import Client, StdioServerParameters

        self.record("Daily", sample(conditions="day", text="Hidden observation"),
                    dict(kind="claim", id="other", text="Another result"),
                    sample("otherCheck", "other", source="another.tsv"), text="Hidden claim")
        args = ["-B", "-P", "-X", "utf8", "-m", "continuum_next", "--auto", "--home", str(self.store.project.home)]
        env = dict(PYTHONPATH=str(Path(__file__).resolve().parents[1]), PYTHONUTF8="1")
        cwd = self.store.project.location.root
        server = StdioServerParameters(command=sys.executable, args=[*args, "serve"], cwd=cwd, env=env)
        common = dict(query=SOURCE, explain=True, **TARGET)
        request = dict(common, strict=True, require_origin=True, require_match=True)
        cases = [
            ("next_step", dict(common, target_only=True), ["--target-only"]),
            ("context", dict(request, for_use=True, semantic=True),
             ["--for-use", "--semantic", "--require-origin", "--require-match"]),
            ("recall", dict(request, include_archive=False), ["--no-archive", "--require-origin", "--require-match"]),
        ]

        async def run():
            async with Client(server, mode="legacy", read_timeout_seconds=45) as client:
                for name, options, extra in cases:
                    workspace = {} if name == "recall" else {"workspace": self.ws}
                    expected = getattr(self.store, name)(**workspace, **options)
                    response = await client.call_tool("continuum_" + name, options)
                    self.assertFalse(response.is_error, str(response.content)[:350])
                    self.assertEqual(response.structured_content, expected)
                    command = [sys.executable, *args, "--strict", "--json", name.replace("_", "-"),
                               SOURCE, "--version", "build7", "--conditions", "night", "--explain", *extra]
                    raw = subprocess.check_output(command, cwd=cwd, env={**os.environ, **env}, timeout=30)
                    self.assertEqual(json.loads(raw), expected)
                    self.assertNotIn("Hidden", canonical(expected))
                    if name == "next_step":
                        self.assertFalse(expected["decisions"])
                        self.assertEqual(expected["warnings"][0]["claim"], "load")
                        self.assertNotIn("Another result", canonical(expected))
                        plain = subprocess.check_output([arg for arg in command if arg != "--json"], cwd=cwd,
                                                        env={**os.environ, **env}, timeout=30).decode("utf-8")
                        self.assertIn("Основание выбора · source · load", plain)
                        self.assertNotIn("Hidden", plain)

        asyncio.run(run())
