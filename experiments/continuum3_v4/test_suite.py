"""Инварианты координатора. Настоящие ответы II во время тестов не нужны."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import analysis, design, suite, synthesis
from .evidence import Evidence, audit_chain, digest, file_hash, read, save
from .worlds import generate


class IndependentComparisons(unittest.TestCase):
    def test_equal_arms_do_not_prove_exact_equality(self):
        pair = dict(branches={b: dict(solved=1) for b in ("F", "I")})
        table = analysis.paired([pair] * 128, "F", "I", "binary")
        self.assertEqual((table["effect"], table["ties"], table["mcnemar"]), (0, 128, 1))
        self.assertLess(0, table["ci95"][1])
        self.assertLess(table["ci95"][1], table["simultaneous"][1])
        self.assertLess(table["simultaneous"][1], .05)
        self.assertEqual(analysis.exact(6, 0), 2/64)

    def test_paired_cost_is_not_mean_of_percentages(self):
        cases = [dict(branches=dict(F=dict(cost=f), G=dict(cost=g))) for f, g in [(1, 2), (9, 8)]]
        report = analysis.paired(cases, "F", "G", "saving")
        self.assertEqual((report["wins"], report["losses"], report["effect"]), (1, 1, 0))

    def test_randomization_block_is_never_split(self):
        project = lambda i: dict(branches=dict(F=dict(solved=i), I=dict(solved=1-i)))
        results = [project(i % 2) for i in range(16)]
        with self.assertRaises(ValueError):
            analysis.paired(results[:-1], "F", "I", "binary", 8)
        pair = analysis.paired(results, "F", "I", "binary", 8)
        self.assertEqual((pair["units"], pair["bootstrap95"]), (2, [0., 0.]))
        self.assertNotEqual(pair["bootstrap95"], analysis.paired(results, "F", "I", "binary")["bootstrap95"])


class Integrity(unittest.TestCase):
    def test_duplicate_lost_changed(self):
        plan = dict(sizes=dict(I=2))
        rows = [dict(direction=d, index=i, project=str(i)) for d, i in suite.allocate(plan)]
        index = dict(projects=rows, prereg=digest(plan))
        suite.check_index(index, plan)
        for other in (rows[:1], rows + rows, [rows[0], dict(rows[1], project="0")], rows[::-1]):
            with self.assertRaises(ValueError):
                suite.check_index(dict(index, projects=other), plan)
        with self.assertRaises(ValueError):
            suite.check_index(index, plan | {"changed": True})

    def test_reference_and_event_chain(self):
        with TemporaryDirectory() as tmp:
            root, vault = Path(tmp)/"run", Path(tmp)/"keys"
            public, private = generate("I", "open", 41224, 0)
            a, b = root/"inputs/I/0.json", vault/"I/0.json"
            save(a, public)
            save(b, private)
            row = dict(index=0, project=public["project"], direction="I",
                       public=file_hash(a), private=file_hash(b))
            self.assertEqual(suite.pair(root, vault, row), (public, private))
            b.write_bytes(a.read_bytes())
            with self.assertRaises(ValueError):
                suite.pair(root, vault, row)
            path = root / "stream"
            log = Evidence(path, "I", "p", "full", "t")
            log.emit("input", 9)
            log.emit("choice", 0)
            self.assertEqual(len(audit_chain(path)), 2)
            path.write_bytes(path.read_bytes().replace(b"choice", b"change"))
            with self.assertRaises(ValueError):
                audit_chain(path)

    def test_config_anchored(self):
        import continuum_next
        if continuum_next.__version__ != "2.7.1":
            with self.assertRaisesRegex(ValueError, "wrong installed core"):
                design.design("open")
            return
        plan = design.design("open")
        bad = deepcopy(plan)
        bad["limits"]["requests"] += 1
        with self.assertRaises(ValueError):
            design.require_pinned(bad)
        with self.assertRaises(ValueError):
            design.require_pinned(plan, digest(bad))

    def test_no_final_without_pin_or_distinct_folders(self):
        with TemporaryDirectory() as tmp:
            root, vault = Path(tmp)/"empty", Path(tmp)/"vault"
            with self.assertRaises(ValueError):
                suite.prepare(root, vault, "final")
            self.assertFalse(root.exists())
            with self.assertRaises(ValueError):
                suite.prepare(root, root/"vault", "open")


class SynthesisProof(unittest.TestCase):
    def test_recovery_requires_new_paid_measurement(self):
        public, private = generate("I", "open", 41224, 0)
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            result = synthesis.run_project(public, private, work)
            self.assertEqual(result, synthesis.recount(work, public, private))
            self.assertEqual(result["branches"]["EXACT"]["repeat"], 1)
            self.assertEqual(result["branches"]["EXACT"]["solved"], 0)
            diagnostics = result["details"]["diagnostics"]
            self.assertTrue(diagnostics["noise"]["solved"])
            self.assertTrue(diagnostics["false"]["error"])
            self.assertTrue(diagnostics["without-0"]["recovered"])
            receipt = read(work / "recover-observation.json")
            self.assertNotIn(receipt["id"], private["support"])
            self.assertEqual(read(work / "recover-request.json")["price"], 1)
            (work / "recover-observation.json").write_bytes(b"{}\n")
            with self.assertRaises(ValueError):
                synthesis.recount(work, public, private)


if __name__ == "__main__":
    unittest.main()
