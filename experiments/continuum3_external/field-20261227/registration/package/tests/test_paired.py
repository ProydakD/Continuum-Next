"""Synthetic fixtures only. No Continuum evaluation data."""
import json
from pathlib import Path
import tempfile
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import paired


class Paired(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.plan, self.data = (Path(tmp.name)/f for f in ("plan", "obs"))
        ids = [("a","e","1"), ("a","e","2"), ("a","f","1"), ("b","e","1"), ("c","g","1")]
        self.ids = [dict(zip(paired.KEY,key)) for key in ids]
        self.rows = [dict(**key, candidate=x, control=y, candidate_critical=False,
                          control_critical=(i==3))
                     for i,(key,(x,y)) in enumerate(zip(self.ids,[(1,0),(0,1),(1,0),(1,0),(0,1)]))]

    def run_case(self, track="A"):
        for p, rows in [(self.plan,self.ids),(self.data,self.rows)]:
            p.write_text("".join(json.dumps(r)+"\n" for r in rows),encoding="utf-8")
        return paired.aggregate(track,self.plan,self.data)

    def test_equal_family_event_weight(self):
        self.rows.reverse()
        s = self.run_case()
        self.assertAlmostEqual(s["macro"],1/6)
        self.assertEqual(s["per_family"],dict(a=.5,b=1,c=-1))
        self.assertEqual(s["omit_family"],dict(a=0,b=-.25,c=.75))
        self.assertEqual(s["critical_pairs"]["control"],1)

    def test_time_ratio(self):
        for r in self.rows:
            r.update(candidate=3,control=4)
        self.assertAlmostEqual(self.run_case("B")["macro"],.25)

    def test_duplicate(self):
        self.rows.append(self.rows[0])
        with self.assertRaises(ValueError): self.run_case()

    def test_missing(self):
        self.rows.pop()
        with self.assertRaises(ValueError): self.run_case("C")

    def test_unplanned(self):
        self.ids.pop()
        with self.assertRaises(ValueError): self.run_case()

    def test_zero_time(self):
        with self.assertRaises(ValueError): self.run_case("B")

    def test_bad_values(self):
        for v in (None, float("nan"), 2, True, "0"):
            self.rows[0]["control"] = v
            with self.assertRaises(ValueError): self.run_case("C")

    def test_critical_not_missing(self):
        del self.rows[0]["candidate_critical"]
        with self.assertRaises(ValueError): self.run_case()

    def test_one_family(self):
        self.ids = self.ids[:3]
        self.rows = self.rows[:3]
        self.assertIsNone(self.run_case()["omit_family"]["a"])

    def test_duplicate_field(self):
        self.plan.write_text('{"family":"a","family":"b","event":"m","repeat":"2"}',encoding="utf-8")
        with self.assertRaises(ValueError): paired.read(self.plan,False)


if __name__ == "__main__":
    unittest.main()
