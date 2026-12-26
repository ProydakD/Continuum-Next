"""Спорные замеры донора при неполной карте методов."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from continuum_next import Store


TARGET = dict(version="v2", conditions="bench")
CONFLICT = "conflicting_observations"


def plan(key, text, cost=2):
    return dict(kind="experiment", id=key, text=text, cost=cost, seconds=1, risk=0,
                hypotheses=["a", "b"], outcomes=[dict(id="yes", excludes=["a"]),
                                                 dict(id="no", excludes=["b"])], **TARGET)


def fact(key, claim, stance, *, project_version="v2", conditions="bench"):
    return dict(kind="evidence", id=key, text=claim, claim=claim, source="source." + key,
                stance=stance, version="meter1", project_version=project_version, conditions=conditions)


def reading(key, claim, outcome, stance="supports"):
    proof = fact("proof." + key, claim, stance)
    trial = dict(kind="attempt", id="try." + key, text="Reading", experiment=key,
                 source=proof["source"], status="observed", hypotheses=["a", "b"], cost=2, seconds=1,
                 evidence_id=proof["id"], result="read", outcome=outcome, retry_when="next", **TARGET)
    return [proof, trial]


def start(store, name, designs):
    task = store.create_task(name, "Locate fault", "Measure", version="v2",
                             required_conclusions=["b"])["id"]
    store.claim_task(task, expected_revision=1)
    claims = [dict(kind="claim", id=h, text=h, scope="service") for h in ("a", "b")]
    store.checkpoint_task(task, "Measure", "Plans", expected_revision=2, release=False, entries=claims + designs)
    return task


class PartialMap(unittest.TestCase):
    def test_foreign_fact_cannot_resolve_disagreement(self):
        with TemporaryDirectory() as work:
            store = Store(Path(work) / "probe.db", actor="tester", strict=True)
            current = start(store, "current", [plan("scan.a", "test A", 1), plan("scan.b", "test B")])
            donor = start(store, "past", [plan("scan.b", "test B"), plan("alias", "test B")])
            bindings = [dict(task_id=t, experiment="scan.b", method="read.b", hit=["yes"], miss=["no"])
                        for t in (current, donor)]
            policy = dict(workspace="lab", task_id=current, scope="service", **TARGET, bindings=bindings)
            readings = reading("scan.b", "b", "yes") + reading("alias", "a", "no")
            for revision, batch in enumerate((readings, [fact("extra", "a", "contradicts", conditions="stage")],
                                              [dict(kind="withdraw", target="extra", reason="revoke")]), 3):
                store.checkpoint_task(donor, "Next", "Reading", expected_revision=revision, release=False,
                                      entries=batch)
                answer = store.recommend(current, policy=policy, objective="note_rank", compare_history=True, **TARGET)
                score = next(r for r in answer["ranked"] if r["id"] == "scan.b")
                with self.subTest(revision=revision):
                    self.assertEqual((score["hits"], score["sources"], score["estimate"], answer["recommended"]),
                                     (0, 0, "1/2", "scan.a"))
                    self.assertEqual({r["attempt"]: (r["used"], r["reason"]) for r in answer["observations"]},
                                     {"try.scan.b": (False, CONFLICT), "try.alias": (False, CONFLICT)})
