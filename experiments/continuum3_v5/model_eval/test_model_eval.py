"""Автономные контроли III. Фикстуры ответов — только внутри тестов, не замеры API."""

import json
import sqlite3
import unittest
from collections import Counter, defaultdict
from contextlib import closing
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from . import history
from .branches import BRANCHES, build_plan, present, route
from .combine import combine
from .forms import MODELS, TEXTS, as_text, body, compact, derive
from .plans import assignments, digest, file_hash, read_lines, save, tune
from .receipts import assignment_id, index_receipts, observe
from .scoring import evaluate, pair_result
from .tables import panel_row


def example(bits="10110"):
    matches = [dict(id=f"record{i}", input=f"input{i}", value=int(bit),
                    scope="mine", version="new", active=True) for i, bit in enumerate(bits)]
    invalid = [dict(matches[0], id="wrongVersion", version="old", value=0),
               dict(matches[0], id="withdrawn", active=False, value=0),
               dict(matches[0], id="otherScope", scope="notMine", value=0)]
    return dict(domain="dev", scope="mine", version="new", inputs=[r["input"] for r in matches],
                table=[[0, 1], [1, 0]], probes=["red", "blue"], history=invalid + matches)


def snapshot(view):
    return dict(history=view["history"], revision=len(view["history"]) + 1, rule=derive(view))


def fixture(series, assignment, answer, tokens=11):
    aid = assignment_id(series, assignment)
    m = assignment["body"]["model"]
    sha = digest(assignment["body"])
    result = dict(transport="received", status="completed", model=m, response_id="synthetic-" + aid,
                  effort="xhigh", profile_match=True, reason=None, http=200, format_valid=True,
                  parsed=answer, text=compact(answer), calls=[], price={"usd": "0.001"},
                  usage=dict(input_tokens=tokens, output_tokens=3, input_tokens_details={"cached_tokens": 0},
                             output_tokens_details={"reasoning_tokens": 1}))
    return dict(**{k: v for k, v in assignment.items() if k != "body"}, attempt=1,
                assignment_id=aid, dispatch_id=aid + ":step-0:try-1", parent=None, requested_model=m,
                body_sha256=sha, wire_sha256=sha, sent="2026-01-01T10:00:00+00:00",
                finished="2026-01-01T10:00:01+00:00", state="terminal", result=result)


class PresentationTests(unittest.TestCase):
    def test_xor_and_every_support(self):
        self.assertEqual(derive(example()), dict(probe="blue", supports=[f"record{i}" for i in range(5)]))
        self.assertEqual(derive(example("10010"))["probe"], "red")
        for i in range(5):
            view = example()
            view["history"][3 + i]["active"] = False
            self.assertIsNone(derive(view))
            self.assertEqual(route(view)[0], "FULL")

    def test_exact_and_ambiguous(self):
        view = example("1")
        self.assertEqual(route(view)[0], "ONE")
        self.assertEqual(derive(view)["supports"], ["record0"])
        view["history"].append(dict(view["history"][-1], id="duplicate"))
        self.assertIsNone(derive(view))
        self.assertEqual(route(view)[0], "FULL")

    def test_structured_and_text_are_lossless(self):
        for bits in ("1", "10110"):
            view = example(bits)
            for fmt in TEXTS:
                forms, audit = present(view, snapshot(view), snapshot(view), fmt)
                self.assertEqual(set(forms), set(BRANCHES))
                self.assertEqual(forms["FULL"], forms["SQL"])
                self.assertEqual(forms["ADAPTIVE"], forms["ONE" if len(bits) == 1 else "FULL"])
                self.assertEqual(json.loads(forms["FULL"]), snapshot(view))
                self.assertEqual(json.loads(forms["RAW"]), view["history"])
                self.assertEqual(json.loads(forms["ONE"]), [view["history"][3]])
                self.assertEqual(forms["EMPTY"], "[]")
                self.assertEqual(len(forms["RAW"]), len(forms["NOISE"]))
                self.assertEqual(audit["visible_ids"]["TXT"], audit["visible_ids"]["FULL"])
                self.assertEqual(forms["TXT"], as_text(view["history"], fmt))
                self.assertTrue(forms["TXT_RULE"].startswith(forms["TXT"] + "\n"))
                for row, line in zip(view["history"], forms["TXT"].splitlines(), strict=True):
                    for k in ("input", "version", "scope", "id", "value"):
                        self.assertIn(str(row[k]), line)
                    self.assertIn("действует" if row["active"] else "отозван", line)

    def test_blind_control_and_single_choice(self):
        inputs = {}
        for bits in ("10110", "10010"):
            view = example(bits)
            forms, _ = present(view, snapshot(view), snapshot(view), TEXTS[0])
            inputs[bits] = {k: body(view, "replication", v) for k, v in forms.items()}
        identical = {name for name in BRANCHES if inputs["10110"][name] == inputs["10010"][name]}
        self.assertEqual(identical, {"EMPTY", "NOISE", "ONE"})
        for request in inputs["10110"].values():
            self.assertEqual(request["model"], "gpt-6.2-sol")
            self.assertNotIn("tools", request)
            self.assertEqual(request["reasoning"], {"effort": "xhigh"})
            self.assertIs(request["store"], False)
            self.assertEqual(request["truncation"], "disabled")


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.view = example()
        self.proof = derive(self.view)
        key = dict(project="project", case="case", world="m0")
        self.assignment = next(assignments(key, self.view, {("primary", "TXT"): "fixture"}))
        self.record = fixture("fixture", self.assignment, self.proof)

    def grade(self, records):
        with TemporaryDirectory() as work, closing(sqlite3.connect(":memory:")) as db:
            path = Path(work) / "fixture.jsonl"
            save(path, records)
            index_receipts(db, [path])
            return observe(db, "fixture", self.assignment, self.view, self.proof)

    def test_stale_duplicate_missing(self):
        for records in ([], [self.record, self.record], [dict(self.record, wire_sha256="wrong")],
                        [dict(self.record, world="m1")], [dict(self.record, attempt=2)]):
            with self.assertRaises(ValueError):
                self.grade(records)

    def test_choice_distinct_from_supports_and_completion(self):
        self.assertTrue(self.grade([self.record])["supported"])
        record = fixture("fixture", self.assignment, dict(probe="blue", supports=[]))
        result = self.grade([record])
        self.assertTrue(result["correct"])
        self.assertFalse(result["supported"])
        record["result"]["profile_match"] = False
        self.assertEqual(self.grade([record])["missing"], "profile_mismatch")
        record["result"].update(profile_match=True, status="incomplete", format_valid=False)
        self.assertEqual(self.grade([record])["missing"], "incomplete")

    def test_retry_after_rejection_only(self):
        retry = dict(self.record, attempt=2, dispatch_id=self.record["assignment_id"] + ":step-0:try-2")
        denied = dict(self.record, result=dict(transport="rejected", http=429))
        observation = self.grade([retry, denied])
        self.assertTrue(observation["correct"])
        self.assertEqual(observation["attempts"], 2)
        self.assertIsNone(observation["usd"])
        with self.assertRaises(ValueError):
            self.grade([dict(self.record, result=dict(transport="unknown")), retry])

    def test_observed_error_caps_even_one_missing(self):
        wrong = self.grade([fixture("fixture", self.assignment, dict(probe="invalid", supports=[]))])
        missing = dict(wrong, world="m1", valid=False, missing="unknown")
        self.assertFalse(pair_result([wrong, missing])["high"])
        self.assertTrue(pair_result([self.grade([self.record]), missing])["high"])

    def test_equal_composition_weights(self):
        grouped = defaultdict(Counter)
        for branch, correct in (("ADAPTIVE", 130), ("TXT", 65)):
            grouped["primary", "block", "grid", branch].update(n=130, valid=130, sent=130,
                                                               correct=correct, high=correct)
            grouped["primary", "block", "extra", branch].update({"n": 12, "valid": 11, "sent": 12,
                                                                  "missing:refusal": 1, "high": 1})
        row = panel_row(grouped, "primary", "block", ("ADAPTIVE", "TXT"), "III")
        self.assertEqual((row["a"], row["b"], row["n"]), (0.5, 0.25, 142))
        self.assertAlmostEqual(row["a_hi"], 0.5 + 1 / 24)
        self.assertEqual(row["b_missing"], {"refusal": 1})


def miniature_block(block="test"):
    # Упрощённая только для проверки конвейера фикстура: не вход независимого судьи.
    cases = list(product(range(5), range(13), range(2))) + [(0, 0, 0)] * 36
    labels = ["grid"] * 130 + ["exact"] * 12 + ["extra"] * 12 + ["recover"] * 6 + ["refuse"] * 6
    for i, ((c, p, order), variant) in enumerate(zip(cases, labels, strict=True)):
        names = {"exact": "A", "extra": "B", "grid": "B", "recover": "C", "refuse": "C"}
        bits = ("1", "0") if variant == "exact" else ("10110", "10010")
        mirrors = list(map(example, bits))
        if variant == "refuse":
            for view in mirrors:
                view["history"].pop()
        yield dict(project=f"{block}-{i}", case="fixture", visible=dict(mirrors=mirrors),
                   private=dict(block=block, origin=block, variant=variant, family=names[variant],
                                component=c, position=p, order=order))


class PipelineTest(unittest.TestCase):
    def test_merge_independent_fixture_blocks(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            parts = []
            for block in ("one", "two"):
                part = root / block
                part.mkdir()
                parts.append(part)
                roster = [{k: v for k, v in row.items() if k != "visible"} | {"domain": "dev"}
                          for row in miniature_block(block)]
                save(part / "roster.jsonl", roster)

                def synthetic_observations():
                    for row in roster:
                        for role, branch, world in product(MODELS, BRANCHES, ("m0", "m1")):
                            yield dict(project=row["project"], case=row["case"], domain="dev", **row["private"],
                                       role=role, branch=branch, analysis_branch=branch, world=world,
                                       series="III-final-v1", body_sha256="fixture", transport=None,
                                       model=None, required_index=1, answer_index=None, missing="prepared",
                                       attempts=1, dispatched=0, completed=False, format_valid=False,
                                       valid=False, correct=False, supported=False, refusal=False,
                                       required_refusal=False, false_confidence=False,
                                       input_tokens=None, output_tokens=None, cached_tokens=None,
                                       reasoning_tokens=None, visible_output_tokens=None,
                                       elapsed_s=None, usd=None, min_usd=None, max_usd=None)

                save(part / "observations.jsonl", synthetic_observations())
                save(part / "summary.json", [dict(phase="final", blocks=1, observations=36 * len(roster),
                     builder="fixture", selection_sha256="fixture", scoring={},
                     files={p.name: file_hash(p) for p in part.glob("*.jsonl")})])
            result = combine(root / "combined", parts, 2)
            self.assertEqual(result["observations"], 2 * 166 * 36)
            self.assertEqual(result["roles"]["primary"]["status"], "not_dispatched")
            with self.assertRaises(ValueError):
                combine(root / "duplicate", [parts[0], parts[0]], 2)
            with self.assertRaises(ValueError):
                combine(root / "incomplete", parts, 3)

    def test_no_network_tuning_and_check(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, cert = root / "worlds", root / "mock-proof"
            tune_dir, check = root / "tune", root / "check"
            tune_fixture, check_fixture = root / "txt-fixtures", root / "arm-fixtures"
            selection, scores = root / "selection", root / "scores"
            rows = list(miniature_block())
            save(source, rows)
            proofs = {r["project"]: dict(project=r["project"], study="III", case=r["case"],
                                         row_sha256=digest(r), variant=r["private"]["variant"],
                                         mirrors=[derive(v) or dict(probe=None, supports=[])
                                                  for v in r["visible"]["mirrors"]]) for r in rows}
            save(cert, proofs.values())

            def simulated(series, queue):
                for a in queue:
                    answer = proofs[a["project"]]["mirrors"][int(a["world"][1])]
                    yield fixture(series, a, answer, tokens=1 if a["branch"] == "register" else 2)

            tune(source, tune_dir)
            plan = json.loads((tune_dir / "plan.json").read_bytes())
            save(tune_fixture, simulated(plan["series"], reversed(plan["assignments"])))
            chosen = evaluate(SimpleNamespace(action="choose", plan_dir=tune_dir, source=source,
                                              receipts=tune_fixture, certificates=cert, out=selection))
            self.assertEqual(chosen["styles"], dict.fromkeys(MODELS, "register"))
            # Подменяем только внутренний снимок этого unit-теста. Не проверка Store или SQL.
            repo = root / "check.history"
            repo.mkdir()
            mock = []
            for identity, view in history.ordered(rows):
                fake = {"projection": snapshot(view)}
                mock.append(dict(**identity, input_sha256=digest(view), full=fake, sql=fake))
            save(repo / "comparison.jsonl", mock)
            save(repo / "timings.jsonl", [])
            save(repo / "manifest.json", [dict(source_sha256=file_hash(source),
                 builder=file_hash(Path(history.__file__)), comparison_sha256=file_hash(repo / "comparison.jsonl"),
                 timings_sha256=file_hash(repo / "timings.jsonl"), equal_mirrors=332)])
            manifest = build_plan(source, check, "check", selection)
            self.assertEqual(manifest["assignments"], 332 * 2 * 8)
            queue = read_lines(check / "assignments.jsonl")
            save(check_fixture, simulated("III-check-v1", queue))
            reshuffled = root / "reshuffled"
            save(reshuffled, reversed(list(read_lines(tune_fixture))))
            result = evaluate(SimpleNamespace(action="score", plan_dir=check, source=source,
                              receipts=check_fixture, certificates=cert, out=scores,
                              tune_dir=tune_dir, tune_receipts=reshuffled))
            self.assertEqual(result["observations"], 332 * 2 * 9)
            main, guard = read_lines(scores / "primary.jsonl")
            self.assertEqual((main["a"], main["b"], main["n"]), (1, 1, 142))
            self.assertEqual((guard["a"], guard["b"], guard["n"]), (1, 1, 12))
