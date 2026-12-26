"""Контракт отдельного пересчёта; только синтетические данные."""
import importlib.util
import math
import unittest
from pathlib import Path


SOURCE = Path(__file__).resolve().parents[1] / "artifacts/continuum3-v6/roles/replay/replay.py"
spec = importlib.util.spec_from_file_location("independent_t6", SOURCE)
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)


class ReplayTest(unittest.TestCase):
    def test_strict_json(self):
        for packet in (b'{"x":0,"x":1}', b'{"a":NaN}', b'{"n":Infinity}', b'\xef\xbb\xbf{}'):
            with self.subTest(packet=packet), self.assertRaises(replay.Disagreement):
                replay.parse(packet, "input:1")

    def test_duplicate_assignment_reports_second_line(self):
        a = replay.Record(project="p", case="c", arm="m")
        b = replay.Record(a)
        b.source = "assignments.jsonl:2"
        with self.assertRaisesRegex(replay.Disagreement, "assignments.jsonl:2"):
            replay.index([a,b], "project case arm")

    def test_incomplete_pairs(self):
        with self.assertRaises(replay.Disagreement):
            replay.estimates("I", [dict(project="p",metric="I",a=.4,b=.5,violations=0)])

    def test_equal_clusters_not_tasks(self):
        self.assertAlmostEqual(replay.effect("I",[1,0],[0,.25]),.375)
        with self.assertRaises(ValueError):
            replay.lower_bound([1.01],True)

    def test_boundary_signs(self):
        self.assertEqual(replay.lower_bound([-1]*10,False), -1)
        self.assertAlmostEqual(replay.lower_bound([1]*6,False), -.362892, places=5)
        self.assertLess(replay.lower_bound([1]*10,False),.05)
        self.assertGreaterEqual(replay.lower_bound([1]*11,False),.05)
        self.assertLess(replay.lower_bound([0]*305,True),-.02)
        self.assertGreaterEqual(replay.lower_bound([0]*306,True),-.02)
        self.assertEqual(replay.lower_bound([0,.5,-1],True),replay.lower_bound([-1,0,.5],True))

    def test_paired_bootstrap_and_weights(self):
        for series, point in [("II",1-math.sqrt(.8*.9)),("III",1-26/30)]:
            rows = [dict(project=p,metric=m,a=a,b=b,violations=0)
                    for p,a,b in [("я",8,10),("a",18,20)] for m in [series,series+"_guard"]]
            stats = replay.estimates(series,rows)
            self.assertAlmostEqual(stats[series]["point"],point)
            self.assertEqual(stats[series]["projects"],["a","я"])
            self.assertEqual(stats[series]["by_seed"],stats[series+"_guard"]["by_seed"])
            for pair in stats[series]["by_seed"].values():
                self.assertAlmostEqual(pair[0],.1)
                self.assertAlmostEqual(pair[1],.2)

    def test_degenerate_is_not_a_positive_interval(self):
        stats = replay.estimates("III",[dict(project="p",metric=m,a=1,b=2,violations=0)
                                         for m in ("III","III_guard")])
        self.assertIsNone(stats["III"]["interval"])
        self.assertIsNone(stats["III"]["reaches"])

    def test_reopen_time_and_nearest_rank_writes(self):
        clocks = dict(launch=10,reading=12,decoded=13,ready=15,start=16,
                      opened=20,closing=90,done=100,received=110)
        segment = dict(**clocks,exit=0,error=None,startup_ns=4,instrument_ns=4,
                       policy={"journal_mode":"wal","synchronous":2})
        trial = dict(parts=[segment,segment],count=200,wall_ns=164)
        self.assertEqual(replay.time_trial(trial,list(range(100,0,-1))),(.82,95))
        with self.assertRaises(replay.Disagreement):
            replay.time_trial(trial,[0]*100)

    def test_admission_has_to_be_fresh(self):
        step = dict(costs=[1,2],allowed=True,link="l",object="o")
        probe = dict(link="l",object="o",channel=0,fresh=True)
        event = dict(action={"first":0},result=dict(probes=[probe],decision=0))
        self.assertEqual(replay.charge(step,event),(1,1,True))
        self.assertEqual(replay.charge(step,None),(0,3,False))
        self.assertEqual(replay.charge(step|{"allowed":False},None),(0,None,False))
        probe["object"]="old"
        self.assertEqual(replay.charge(step,event),(1,3,False))
        event["result"]["probes"] *= 4
        self.assertEqual(replay.charge(step,event),(4,4,False))

    def test_selection_not_just_identifiers(self):
        record = {"id":"n","active":True,"text":"достоверно"}
        proof = {"solutions":[["n"]],"records":{"n":record}}
        answer = {"status":"ok","records":[record]}
        size = len(replay.encode([record]))
        self.assertTrue(replay.retrieval_score(answer,proof,[1,size]))
        self.assertFalse(replay.retrieval_score(answer,proof,[1,size-1]))
        self.assertFalse(replay.retrieval_score(answer|{"records":[record|{"text":"x"}]},proof,[1,size]))
        guard = {"solutions":[]}
        self.assertTrue(replay.retrieval_score(dict(status="abstain",records=[]),guard,[1,2]))
        self.assertFalse(replay.retrieval_score(dict(status="error",records=[]),guard,[1,2]))


if __name__ == "__main__":
    unittest.main()
