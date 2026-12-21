"""Поддержка утверждения и применимость к наблюдаемой версии — разные вещи."""
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from continuum_next import ConflictError, Store
from continuum_next.selection import select_claims


OLD = sha256(b"items\n16\n").hexdigest()
NEW = sha256(b"items\n15\n").hexdigest()


def observation(name, claim, source, **fields):
    return {"kind": "evidence", "id": name, "claim": claim, "source": source, "text": name,
            "stance": "supports", **fields}


def status(packet):
    return {row["id"]: row["state"] for row in packet["claims"]}


class Revalidation(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        db = Path(scratch.name) / "probe.sqlite3"
        a = Store(db, actor="observer")
        self.b = Store(db, actor="auditor")
        self.task = a.create_task("Reconcile", "Check export", "Compare")["id"]
        a.claim_task(self.task, expected_revision=1)
        a.checkpoint_task(self.task, "Confirm", "Counted 16", expected_revision=2, entries=[
            {"kind": "claim", "id": "count", "text": "16 units", "test": "recount"},
            observation("file", "count", "export.csv", sha256=OLD),
            {"kind": "claim", "id": "match", "text": "Matches", "requires": ["count"]},
            observation("check", "match", "list"),
            {"kind": "claim", "id": "end", "text": "Done", "requires": ["match"]},
            observation("final", "end", "acceptance"),
            {"kind": "claim", "id": "other", "text": "Independent"},
            observation("stable", "other", "aux", version="r1", conditions="local"),
        ])
        self.b.claim_task(self.task, expected_revision=3)

    def check(self, revision, digest):
        return self.b.verify_source(self.task, "file", expected_revision=revision, sha256=digest,
                                    conditions="local", reason="file digest")

    def save(self, revision, entries):
        return self.b.checkpoint_task(self.task, "Check", "QA", expected_revision=revision, entries=entries,
                                      release=False)

    def test_change_withdrawal_and_explicit_revalidation(self):
        self.check(4, OLD)
        before = self.b.handoff(self.task)
        self.assertEqual(before["evidence"][0]["applicability"], "verified")
        self.check(5, NEW)
        packet = self.b.handoff(self.task)
        expected = {"count": "stale", "match": "needs_revalidation", "end": "needs_revalidation",
                    "other": "supported"}
        self.assertEqual(status(packet), expected)
        self.assertEqual(packet["claims"][0]["support"], "supported")
        self.assertEqual(packet["task"]["result"], "Counted 16")
        self.assertEqual(packet["task"]["next_step"], "Confirm")
        selected = select_claims(packet, ["end", "other"])
        self.assertEqual([r["id"] for r in selected["included"]], ["other"])
        self.assertEqual(selected["excluded"][0]["example_path"], ["end", "match", "count"])
        self.assertEqual(selected["basis"][0]["evidence"], [])
        self.assertEqual(selected["basis"][0]["inapplicable"][0]["sha256"], OLD)
        self.assertEqual(selected["basis"][0]["inapplicable"][0]["verification"]["sha256"], NEW)
        with self.assertRaises(ConflictError):
            self.b.finish_task(self.task, "accept", expected_revision=6, conclusions=["match"])
        self.save(6, [observation("counter", "count", "bench", stance="contradicts")])
        self.assertEqual(status(self.b.handoff(self.task))["count"], "contested")
        self.save(7, [{"kind": "withdraw", "target": "counter", "reason": "wrong bench"}])
        self.assertEqual(status(self.b.handoff(self.task)), expected)
        self.assertEqual(self.b.handoff(self.task, revision=5), before)
        self.check(8, OLD)
        self.assertEqual(set(status(self.b.handoff(self.task)).values()), {"supported"})
        self.b.finish_task(self.task, "OK", expected_revision=9, conclusions=["end"])
        self.assertEqual(self.b.audit()["events"], 10)

    def test_source_change_evicts_siblings_not_unrelated_evidence(self):
        self.save(4, [observation("sibling", "other", "export.csv", sha256=OLD)])
        self.check(5, NEW)
        self.save(6, [observation("late", "count", "export.csv", sha256=OLD)])
        packet = self.b.handoff(self.task)
        self.assertEqual(status(packet)["count"], "stale")
        self.assertEqual(status(packet)["other"], "supported")
        row = select_claims(packet, ["other"])["included"][0]
        self.assertEqual([r["id"] for r in row["evidence"]], ["stable"])
        self.assertEqual(row["inapplicable"][0]["id"], "sibling")
        self.check(7, OLD)
        # Возврат байтов, обнаруженный для другой записи, не переаттестует соседей.
        rows = {r["id"]: r for r in self.b.handoff(self.task)["evidence"]}
        self.assertEqual(rows["sibling"]["applicability"], "stale")
        self.assertEqual(rows["late"]["applicability"], "stale")

    def test_version_conditions_and_unavailable_source(self):
        def verify(rev, version, conditions):
            self.b.verify_source(self.task, "stable", version=version, expected_revision=rev,
                                 conditions=conditions, reason="manifest")
        verify(4, "r1", "lab")
        self.assertEqual(status(self.b.handoff(self.task))["other"], "stale")
        verify(5, "r2", "local")
        self.assertEqual(status(self.b.handoff(self.task))["other"], "stale")
        verify(6, "r1", "local")
        self.assertEqual(status(self.b.handoff(self.task))["other"], "supported")
        self.b.verify_source(self.task, "stable", verdict="unavailable", expected_revision=7,
                             conditions="local", reason="input missing")
        self.assertEqual(status(self.b.handoff(self.task))["other"], "stale")
        verify(8, "r1", "local")
        self.assertEqual(status(self.b.handoff(self.task))["other"], "supported")

    def test_self_check_does_not_claim_independence_or_reverse_invalidation(self):
        self.save(4, [observation("self", "match", "fixture", sha256=OLD)])
        self.b.verify_source(self.task, "self", expected_revision=5, sha256=OLD,
                             conditions="lab", reason="self-check")
        self.assertEqual(self.b.handoff(self.task)["evidence"][-1]["applicability"], "matched")
        self.save(6, [{"kind": "verification", "target": "file", "verdict": "invalidated",
                       "conditions": "lab", "reason": "wrong sensor"}])
        self.assertEqual(status(self.b.handoff(self.task))["count"], "invalidated")
        with self.assertRaises(ValueError):
            self.check(7, OLD)
        self.save(7, [observation("new", "count", "replacement", sha256=NEW)])
        self.assertEqual(status(self.b.handoff(self.task))["count"], "supported")
        self.assertEqual(self.b.handoff(self.task)["evidence"][0]["applicability"], "invalidated")

    def test_malformed_stale_unleased_and_partial_transactions(self):
        valid = {"kind": "verification", "target": "file", "verdict": "checked", "conditions": "x",
                 "reason": "QA", "sha256": NEW}
        before = self.b.audit()
        for bad in ({"target": "count"}, {"target": "missing"}, {"sha256": OLD.upper()},
                    {"version": "another"}, {"verdict": "verified"}, {"path": "x"}, {"conditions": ""},
                    {"reason": ""}, {"verdict": "invalidated"}, {"actor": "another"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.save(4, [valid, valid | bad])
        with self.assertRaises(ValueError):
            self.b.verify_source(self.task, "file", expected_revision=4, conditions="x", reason="y")
        with self.assertRaises(ConflictError):
            self.check(3, NEW)
        with self.assertRaises(ConflictError):
            Store(self.b.path, actor="unleased").verify_source(
                self.task, "file", expected_revision=4, conditions="x", reason="test", sha256=NEW)
        with self.assertRaises(ConflictError):
            self.b.finish_task(self.task, "bad", expected_revision=4, conclusions=["end"], entries=[valid])
        self.assertEqual(self.b.audit(), before)

    def test_stale_counter_is_not_a_positive_result(self):
        self.save(4, [observation("counter", "count", "compare", stance="contradicts", version="r1")])
        self.b.verify_source(self.task, "counter", expected_revision=5, version="r2",
                             conditions="lab", reason="changed")
        self.assertEqual(status(self.b.handoff(self.task))["count"], "stale")
        with self.assertRaises(ConflictError):
            self.b.finish_task(self.task, "accept", expected_revision=6, conclusions=["match"])

    def test_unpinned_duplicates_and_unrelated_versions_do_not_bypass_change(self):
        self.save(4, [observation("copy", "count", "export.csv"),
                      observation("other-tag", "count", "export.csv", version="r1")])
        self.check(5, NEW)
        self.save(6, [observation("late", "count", "export.csv")])
        self.b.verify_source(self.task, "other-tag", expected_revision=7, version="r1",
                             conditions="local", reason="version not tied to bytes")
        packet = self.b.handoff(self.task)
        self.assertEqual(status(packet)["count"], "stale")
        self.assertEqual({e["applicability"] for e in packet["evidence"] if e["claim"] == "count"}, {"stale"})
        with self.assertRaises(ConflictError):
            self.b.finish_task(self.task, "accept", expected_revision=8, conclusions=["end"])
        self.save(8, [observation("new", "count", "export.csv", sha256=NEW)])
        self.assertEqual(status(self.b.handoff(self.task))["count"], "supported")

    def test_stale_alternative_is_not_a_disproof(self):
        self.save(4, [{"kind": "claim", "id": "fewer", "alternatives": ["count"], "text": "15"},
                      observation("competing", "fewer", "manual", version="r1")])
        self.b.verify_source(self.task, "competing", expected_revision=5, version="r2",
                             conditions="local", reason="new manual tally")
        packet = self.b.handoff(self.task)
        self.assertEqual(status(packet)["count"], "stale")
        self.assertEqual(status(packet)["end"], "needs_revalidation")
        self.assertEqual(packet["claims"][0]["conflicts_with"], ["fewer"])
        with self.assertRaises(ConflictError):
            self.b.finish_task(self.task, "accept", expected_revision=6, conclusions=["end"])
        self.b.verify_source(self.task, "competing", expected_revision=6, verdict="invalidated",
                             conditions="local", reason="unrelated batch")
        self.assertEqual(status(self.b.handoff(self.task))["count"], "supported")

    def test_condition_change_blocks_same_source_copies_but_not_another_bench(self):
        self.save(4, [observation("copy", "other", "aux", version="r1", conditions="local"),
                      observation("elsewhere", "match", "aux", version="r1", conditions="remote")])
        self.b.verify_source(self.task, "stable", expected_revision=5, version="r1",
                             conditions="remote", reason="Сменился стенд")
        self.save(6, [observation("late", "other", "aux", version="r1", conditions="local"),
                      observation("unknown", "other", "aux", version="r1")])
        packet = self.b.handoff(self.task)
        self.assertEqual(status(packet)["other"], "stale")
        self.assertEqual(status(packet)["match"], "supported")
        peers = {e["id"]: e["applicability"] for e in packet["evidence"] if e["source"] == "aux"}
        self.assertEqual(peers, {"stable": "stale", "copy": "stale", "elsewhere": "reported",
                                 "late": "stale", "unknown": "stale"})
        self.b.verify_source(self.task, "stable", expected_revision=7, version="r1",
                             conditions="local", reason="Вернули стенд")
        packet = self.b.handoff(self.task)
        self.assertEqual(status(packet)["other"], "supported")
        self.assertEqual([e["id"] for e in select_claims(packet, ["other"])["included"][0]["evidence"]],
                         ["stable"])
