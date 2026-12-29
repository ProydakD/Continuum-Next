from pathlib import Path
import copy
import hashlib
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from study import K, EMPTY, emit, parse, schedule
from simulate import generate
from analyze import analyze, compare, payback, summary, validate


class StudyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d,cls.c,cls.p,cls.r=generate(1)
        cls.by={(p["arm"],p["step"],p["slot"]):p for p in cls.p}

    def bad(self,index,**kw):
        rows=self.r.copy()
        rows[index]=dict(rows[index],**kw)
        with self.assertRaises(ValueError):
            list(validate(self.d,self.p,rows))

    def test_schedule(self):
        self.assertEqual(len(self.c),240)
        self.assertEqual(schedule(self.d,self.c),self.p)
        self.assertEqual(len(self.by),1080)
        for k in K:
            for a in ("D","D10","D0"):
                self.assertEqual(len({self.by[a,k,s]["parent"] for s in range(1,9)}),1)
            self.assertIsNone(self.by["D0",k,2]["parent"])
            owner="D" if k==10 else "D10"
            self.assertEqual(self.by["D10",k,1]["parent"],self.by[owner,k,0]["id"])
            if k>10:
                self.assertIsNone(self.by["D10",k-9,0]["parent"])
                for i in range(k-8,k+1):
                    self.assertEqual(self.by["D10",i,0]["parent"],self.by["D10",i-1,0]["id"])

    def test_no_observation_update(self):
        i=next(i for i,p in enumerate(self.p) if p["slot"] and p["arm"]=="D")
        self.bad(i,after=EMPTY)
        self.assertEqual(self.by["D",11,0]["parent"],self.by["D",10,0]["id"])

    def test_empty_profile(self):
        i=next(i for i,p in enumerate(self.p) if p["arm"]=="A")
        self.bad(i,after="a"*64)

    def test_no_cross_arm_memory(self):
        hashes={p["arm"]:r["after"] for p,r in zip(self.p,self.r) if p["step"]==1}
        i=next(i for i,p in enumerate(self.p) if p["step"]==2 and p["arm"]=="D")
        self.bad(i,before=hashes["C"])

    def test_missing_and_duplicate(self):
        for rows in [self.r[:-1],self.r[:-1]+[self.r[0]],self.r+[self.r[0]]]:
            with self.assertRaises(ValueError):
                list(validate(self.d,self.p,rows))

    def test_case_hash(self):
        t=copy.deepcopy(self.c)
        t[0]["judge"]="d"*64
        with self.assertRaises(ValueError):
            schedule(self.d,t)

    def test_bad_snapshot_even_if_resealed(self):
        t=copy.deepcopy(self.c)
        t[10]["snapshot"]="f"*64
        with self.assertRaises(ValueError):
            schedule(dict(self.d,cases_sha256=hashlib.sha256(emit(t)).hexdigest()),t)

    def test_no_fake_field(self):
        with self.assertRaises(ValueError):
            schedule(dict(self.d,stage="field"),self.c)
        self.bad(0,stage="field")
        self.bad(0,confirmed=True)

    def test_fresh_sessions(self):
        self.bad(1,session=self.r[0]["session"])
        self.bad(1,receipt=self.r[0]["receipt"])
        self.bad(1,model="other")
        self.bad(1,effort="low")

    def test_no_future_or_swapped_input(self):
        self.bad(7,started_ms=1)
        for key in ["task","judge","snapshot"]:
            self.bad(1,**{key:"f"*64})

    def test_no_invalid_pass(self):
        self.bad(0,critical=1,success=1)
        self.bad(0,status="lost",success=1)
        self.bad(0,success=True)

    def test_incomplete_cost(self):
        i=next(i for i,p in enumerate(self.p) if p["arm"]=="D")
        self.bad(i,cost_microusd=None,memory_microusd=None)
        r=self.r.copy()
        r[i]=dict(r[i],cost_microusd=None,memory_microusd=None,missing_reason="unmetered")
        out=analyze(self.d,self.p,r)
        self.assertIsNone(out["aggregate"][200]["prefix"]["B"]["saving_pct"]["mean"])
        self.assertIn("INCOMPLETE_COST",out["flags"])

    def test_bad_numbers(self):
        for kw in [dict(cost_microusd=-1),dict(cached_input=101),dict(memory_microusd=101)]:
            self.bad(0,**kw)
        for data in ['{"a":1,"a":2}','{"a":NaN}']:
            with self.assertRaises(ValueError):
                parse(data)

    def test_equal_with_all_failures_counted(self):
        x=analyze(self.d,self.p,self.r)
        self.assertEqual(x["main"]["n"],800)
        self.assertEqual(x["diagnostics"]["n"],280)
        self.assertEqual(x["main"]["cost_microusd_per_success"],200)
        self.assertEqual(x["history_growth_200_minus_50_pp"]["mean"],0)
        self.assertIn("NOT_FIELD_DATA",x["flags"])

    def test_growth(self):
        d,c,p,r=generate(2,"growth")
        x=analyze(d,p,r)
        self.assertEqual(x["history_growth_200_minus_50_pp"]["mean"],25)
        self.assertEqual(x["aggregate"][200]["probe"]["D10"]["delta_pp"]["mean"],37.5)
        self.assertEqual(x["aggregate"][200]["prefix"]["B"]["delta_pp"]["mean"],12.5)
        self.assertEqual(x["families"]["sim-01"]["block"][25]["B"]["n"],15)

    def test_recent_advantage_does_not_imply_history(self):
        d,c,p,r=generate(1,"recent")
        x=analyze(d,p,r)["aggregate"][200]["probe"]
        self.assertGreater(x["D0"]["delta_pp"]["mean"],0)
        self.assertEqual(x["D10"]["delta_pp"]["mean"],0)

    def test_zero_success(self):
        r=[dict(row,success=0) for row in self.r]
        out=analyze(self.d,self.p,r)
        self.assertIsNone(out["main"]["cost_microusd_per_success"])
        self.assertIsNone(out["aggregate"][200]["prefix"]["B"]["saving_pct"]["mean"])

    def test_payback_reversal(self):
        def fake(costs):
            return [dict(result=dict(success=1,stale=0,cost_microusd=c)) for c in costs]
        self.assertEqual(payback(fake([1,4,0,1]),fake([2]*4)),dict(first=1,sustained=3,known=True))

    def test_project_weights_and_loo(self):
        v=summary([10,-5,1])
        self.assertEqual(v["mean"],2)
        self.assertEqual(v["loo"],[-2,5.5,2.5])
        self.assertIsNone(summary([15,None])["mean"])

    def test_timeout_remains_in_denominator(self):
        r=[dict(x,status="timeout",success=0) for x in self.r]
        x=analyze(self.d,self.p,r)
        self.assertEqual(x["main"]["status"],{"timeout":800})
        self.assertEqual(x["main"]["success_rate"],0)

    def test_paired_project_resampling(self):
        from uncertainty import bootstrap
        d,c,p,r=generate(3,"growth")
        x=analyze(d,p,r)
        intervals=bootstrap(x,draws=100)["percentile_95"]
        self.assertEqual(intervals["G"],[25,25])
        x["families"]["sim-01"]["comparisons"][200]["prefix"]["B"]["saving_pct"]=None
        self.assertIsNone(bootstrap(x,draws=100)["percentile_95"]["E"])

    def test_private_metadata_is_not_a_case(self):
        c=copy.deepcopy(self.c)
        c[0]["answer_key"]="not-for-export"
        with self.assertRaises(ValueError):
            schedule(dict(self.d,cases_sha256=hashlib.sha256(emit(c)).hexdigest()),c)
