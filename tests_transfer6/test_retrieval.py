"""Серия V: полное основание, равные байты, отказы и повторное чтение."""

from pathlib import Path
import tempfile
import unittest

from experiments.continuum3_v6.oracle.retrieval import certificate, judge
from experiments.continuum3_v6.retrieval.cases import grids, permute, schedule
from experiments.continuum3_v6.retrieval.replay import fold
from experiments.continuum3_v6.retrieval.selection import choose, digest, exhaustive, pack
from experiments.continuum3_v6.retrieval.worker import Detached, answer
from experiments.continuum3_v6.sql import SearchIndex
from experiments.continuum3_v6.worlds import generate


def source(identifier, run, field="key", active=True, requires=()):
    return dict(id=identifier, rev=3, field=field, source="schema", env="qa", version="r",
                run=run, session=identifier, active=active, requires=list(requires), text="ёж")


QUERY = dict(field="key", source="schema", env="qa", version="r", text="ёж", need=2)
HISTORY = [
    source("p", "m", "required"),
    source("a", "1", requires=["p"]), source("b", "1", requires=["p"]),
    source("c", "2", requires=["p"]), source("d", "3", active=False),
]


class TestRetrieval(unittest.TestCase):
    def test_exact_utf8_bound_and_independent_runs(self):
        proof = certificate(HISTORY, QUERY)
        self.assertEqual(proof["solutions"], [["a", "c", "p"], ["b", "c", "p"]])
        self.assertEqual(proof["solutions"], exhaustive(HISTORY, QUERY))
        records = [HISTORY[i] for i in (0, 1, 3)]
        size = len(pack(records))
        idx = Detached(HISTORY)
        self.assertEqual(choose(idx, QUERY, max_bytes=size), ["p", "a", "c"])
        self.assertEqual(choose(idx, QUERY, max_bytes=size-1), [])
        self.assertEqual(choose(idx, QUERY, max_records=2), [])
        self.assertEqual(choose(idx, QUERY, "no_origin"), ["p", "a", "b"])
        self.assertFalse(judge(proof, answer(idx, QUERY, "no_links", [8, 4096])["result"])["success"])

    def test_last_support_removed_and_failure_not_refusal(self):
        history = [dict(HISTORY[0], active=False), *HISTORY[1:]]
        proof = certificate(history, QUERY)
        self.assertEqual(choose(Detached(history), QUERY), [])
        ok = answer(Detached(history), QUERY, "shared", [8, 4096])
        self.assertTrue(judge(proof, ok["result"])["success"])
        error = answer(Detached(history), QUERY, "bad_variant", [8, 4096])
        self.assertEqual(error["result"]["status"], "error")
        self.assertFalse(judge(proof, error["result"])["success"])

    def test_literal_copies_are_not_two_independent_measurements(self):
        copies = [*HISTORY[:3], dict(HISTORY[3], env="production")]
        proof = certificate(copies, QUERY)
        self.assertEqual(proof["solutions"], [])
        self.assertEqual(choose(Detached(copies), QUERY), [])
        unsafe = answer(Detached(copies), QUERY, "no_origin", [8, 4096])
        self.assertEqual(unsafe["ids"], ["p", "a", "b"])
        self.assertFalse(judge(proof, unsafe["result"])["success"])

    def test_independent_sql_and_shared_algorithm_after_update(self):
        history = permute(HISTORY)
        proof = certificate(history, QUERY)
        self.assertEqual(proof["solutions"], exhaustive(history, QUERY))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "index.db"
            with SearchIndex(path) as idx:
                idx.build(history)
                ids = choose(idx, QUERY)
                self.assertTrue(judge(proof, dict(status="ok", records=idx.read(ids)))["success"])
                idx.withdraw(ids[0])
                with self.assertRaises(ValueError):
                    idx.read(ids)
            with SearchIndex(path) as idx:
                self.assertEqual(idx.choose(QUERY), [])
                self.assertEqual(choose(idx, QUERY), [])

    def test_hash_covers_actual_view_including_one_withdrawal(self):
        tasks = generate("V", "dev", 0)
        rows, cases = next(grids(tasks, "dev", 0, (256,)))
        for storage in ("full", "sql"):
            groups, _ = schedule(cases, storage)
            for case, group in zip(cases, groups):
                self.assertEqual(set(group), {"query", "delta", "variants"})
                events = rows.copy()
                if group["delta"]:
                    pos = next(i for i, row in enumerate(events) if row["id"] == group["delta"]["id"])
                    events[pos] = group["delta"]
                self.assertEqual(case["visible_hash"], digest(dict(events=events, query=group["query"])))

    def test_reference_tie_break_and_missing_cell(self):
        scored = []
        for arm, ns in (("FULL", 10), ("EXACT", 4), ("HYBRID", 5)):
            for panel in ("main", "guard"):
                for cell in ("rename", "chain", "scope", "independent"):
                    scored.append(dict(step="65536:base:8", arm=arm, panel=panel, cell=cell,
                                       case=cell+panel, project="test", visible_hash="hash",
                                       success=True, violations=[], cost={"elapsed_ns": ns},
                                       status="ok" if panel == "main" else "abstain", ids=[]))
        veto = dict(FULL=False, EXACT=False, HYBRID=False)
        self.assertEqual(fold(scored, ["test"], None, veto)["reference"], "EXACT")
        veto["EXACT"] = True
        self.assertEqual(fold(scored, ["test"], None, veto)["reference"], "HYBRID")
        with self.assertRaises(ValueError):
            fold(scored[1:], ["test"], None, veto)
