from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from continuum_next import Store

from continuum_next.planning import recommend
from continuum_next.recheck import _bundle


class BundleCases(unittest.TestCase):
    def test_interchangeable_checks_keep_the_smallest_id(self):
        groups = [frozenset(f"{key}-{i}" for i in range(8)) for key in "abcdef"]
        cases = [[group] for group in groups] * 3 + [groups[:2], groups[1:4], [frozenset()]]
        result = _bundle(cases, 4)
        self.assertEqual(result["check_ids"], ["a-0", "b-0", "c-0", "d-0"])
        self.assertEqual((result["would_clear"], result["manual"]), (14, 1))

    def test_watch_drift_keeps_all_alternatives_visible(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sources = []
            entries = []
            for claim in ("export", "cache", "writer"):
                entries.append(dict(kind="claim", id=claim, text=claim))
                for i in range(8):
                    name = f"{claim}-{i}"
                    (root / name).write_bytes(b"old")
                    sources.append(dict(kind="file", path=name, source=name, conditions="prod"))
                    entries.append(dict(kind="evidence", id=name, claim=claim, stance="supports",
                                        source=name, conditions="prod", text="ok", sha256=sha256(b"old").hexdigest()))
            watch = root / "watch.json"
            watch.write_text(json.dumps(dict(workspace="lab", sources=sources)), encoding="utf-8")
            store = Store(root / "journal.db", watch=watch)
            task = store.create_task("export", "review", "run", version="app")["id"]
            store.claim_task(task, expected_revision=1)
            store.finish_task(task, "done", expected_revision=2, entries=entries,
                              conclusions=["export", "cache", "writer"])
            self.assertFalse(store.recheck_plan()["checks"])
            for source in sources:
                (root / source["path"]).write_bytes(b"new")
            plain = store.recheck_plan()
            planned = store.recheck_plan(max_checks=8)
            self.assertEqual(len(planned["checks"]), 24)
            self.assertEqual(planned["checks"], plain["checks"])
            self.assertEqual(planned["bundle"]["would_clear"], 3)
            self.assertEqual(len(planned["bundle"]["check_ids"]), 3)


class AttemptScope(unittest.TestCase):
    def test_strict_brief_checks_the_attempt_bench_even_without_filter(self):
        for bench in ("prod", "stage"):
            with self.subTest(bench=bench), tempfile.TemporaryDirectory() as directory:
                store = Store(Path(directory) / "journal.db", strict=True)
                task = store.create_task("export", "review", "run", version="app")["id"]
                store.claim_task(task, expected_revision=1)
                proof = dict(kind="evidence", id="reading", claim="device", source="trace", text="15",
                             stance="contradicts", version="trace:1", conditions="prod")
                entries = [
                    dict(kind="claim", id="clock", text="calibrated"),
                    dict(proof, id="pre", claim="clock", source="timer", stance="supports", conditions=bench),
                    dict(kind="claim", id="device", text="16", requires=["clock"]), proof,
                    dict(kind="attempt", id="a", text="inspect", hypotheses=["device"],
                         version="app", conditions="prod", status="refuted", source="trace",
                         result="15", retry_when="changed", seconds=1, cost=0, evidence_id="reading"),
                ]
                store.checkpoint_task(task, "read", "review", entries=entries, expected_revision=2)
                for target in ("prod", None):
                    card = store.brief(task, conditions=target)
                    alert = dict(reason="review_attempt_source", attempt="a")
                    self.assertEqual(alert in card["warnings"], bench != "prod")


class ProbeGuarantees(unittest.TestCase):
    def test_only_warn_about_the_selected_probe(self):
        plan = dict(id="trace", text="read", seconds=10, cost=0, risk=0, version="v1", conditions="prod",
                    hypotheses=["input", "filter"], outcomes=[
                        dict(id="first", excludes=["input"]), dict(id="second", excludes=["filter"])])
        uncertain = dict(plan, id="quick", seconds=5, outcomes=plan["outcomes"] + [
            dict(id="missing", excludes=[]), dict(id="bad_model", excludes=["input", "filter"])])
        packet = dict(task=dict(id="task", revision=3, head="a" * 64),
                      claims=[dict(id=k, state="proposed") for k in plan["hypotheses"]],
                      experiments=[plan, uncertain])
        options = dict(version="v1", conditions="prod")
        self.assertFalse(recommend(packet, **options)["warnings"])
        for limit in (4, 5, 10):
            result = recommend(packet, **options, objective="one_probe", max_seconds=limit)
            self.assertEqual(result["recommended"], {4: None, 5: "quick", 10: "trace"}[limit])
            self.assertEqual(result["warnings"], [
                dict(reason="no_guaranteed_reduction", experiment="quick", outcomes=["missing", "bad_model"])
            ] if limit == 5 else [])
