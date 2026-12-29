from pathlib import Path
import sys
import unittest
BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE/'analysis'))
from facts import rows
import terminal_window as t


class Additional(unittest.TestCase):
    def setUp(self):
        self.plan=rows(BASE/'reg/hist02/plan.jsonl')
        self.initial=dict(allowed=True,wave=230,at_unix=t.administrative.FIRST-360)
        self.receipt=dict(resource_ready=True,free_bytes=t.DISK,at_unix=t.administrative.SECOND-425,
                          wave=232,allowed=True,end=t.END,prior_stop=t.administrative.SECOND,issues_by_check=0,
                          sealed=sum(x['wave']<=232 for x in self.plan))
        self.obs=[dict(p,started_ms=(t.administrative.SECOND+(-1 if p['wave']<=232 else 1))*1000) for p in self.plan]

    def test_only_new_probes(self):
        self.assertEqual(len(t.verify_remaining(self.plan,232)),48)
        self.assertEqual(len(t.verify_remaining(self.plan,239)),6)
        for k in (231,240):self.assertRaises(ValueError,t.verify_remaining,self.plan,k)

    def test_before_reserve_ineligible(self):
        for k,bad in [('at_unix',t.administrative.SECOND-426),('at_unix',t.END-425),
                      ('resource_ready',False),('free_bytes',t.DISK-1),('wave',231),('wave',240)]:
            self.assertFalse(t.eligible(self.initial,self.receipt|{k:bad}))
        self.assertFalse(t.eligible(self.initial|dict(allowed=False),self.receipt))

    def test_not_a_late_trajectory(self):
        a,b=t.verify_times(self.initial,self.receipt,self.obs)
        self.assertEqual([len(a),len(b)],[1032,48])
        self.obs[-1]['role']='main'
        self.assertRaises(ValueError,t.verify_times,self.initial,self.receipt,self.obs)

    def test_bounds(self):
        for stamp in (t.administrative.SECOND-1,t.END):
            self.obs[-1]['started_ms']=1000*stamp
            self.assertRaises(ValueError,t.verify_times,self.initial,self.receipt,self.obs)

    def test_closed_before_both(self):
        closed=self.receipt|dict(wave=240,sealed=1080,allowed=False)
        for v in self.obs:v['started_ms']=(t.administrative.SECOND-1)*1000
        self.assertEqual(t.verify_times(self.initial,closed,self.obs)[1],[])


if __name__=='__main__':unittest.main()
