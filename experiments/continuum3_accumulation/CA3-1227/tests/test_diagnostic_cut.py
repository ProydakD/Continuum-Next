from pathlib import Path
import sys
import unittest
BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE/'analysis'))
from diagnostic_cut import *
from facts import emit


class Calendar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan=rows(BASE/'reg/hist05/plan.jsonl')
        cls.raw=emit(cls.plan).splitlines(keepends=True)
        cls.n=sum(r['wave']<=200 for r in cls.plan)

    def stamp(self,wave=200):
        n=sum(r['wave']<=wave for r in self.plan)
        now=FIRST-MARGIN
        return dict(run='hist05',resource_ready=True,free_bytes=DISK,initial_stop=FIRST,new_stop=STOP,
                    anchor=dict(events=1080+4*n,head='TEST'),margin=MARGIN,wave=wave,at_unix=now,sealed=n,
                    files={'sealed.jsonl':sha(b''.join(self.raw[:n]))},not_started=1080-n,
                    issues_by_check=0,reason='completed' if wave==240 else 'time',allowed=wave<240,
                    utc=dt.datetime.fromtimestamp(now,dt.timezone.utc).isoformat())

    def observed(self):
        return [dict(v,started_ms=(FIRST-MARGIN-1 if v['wave']<=200 else FIRST)*1000)for v in self.plan]

    def test_exact(self):
        x=self.stamp()
        self.assertTrue(eligible(x))
        self.assertFalse(eligible(dict(x,at_unix=FIRST-MARGIN-1)))
        self.assertFalse(eligible(dict(x,at_unix=STOP-MARGIN)))
        self.assertTrue(eligible(dict(x,at_unix=STOP-MARGIN-1)))
        self.assertEqual((FIRST,STOP),tuple(int(dt.datetime.fromisoformat('2026-12-29T'+stamp+'+00:00').timestamp())-9000
                                               for stamp in ('04:36:58','16:37:04')))

    def test_resource(self):
        for arg in [dict(resource_ready=False),dict(free_bytes=DISK-1),dict(reason='resource')]:
            self.assertFalse(eligible(dict(self.stamp(),**arg)))

    def test_boundaries(self):
        stream=b''.join(self.raw)
        for wave in (1,9,10,11,25,33,40,47,51,100,150,230,232,233,240):
            s=self.stamp(wave)
            stats=verified(self.plan,s,stream)
            self.assertEqual(stats['sealed'],s['sealed'])

    def test_not_early(self):
        obs=self.observed()
        self.assertEqual(len(classify(self.plan,obs,self.stamp())[0]),self.n)
        obs[self.n]['started_ms']-=1
        self.assertRaises(ValueError,classify,self.plan,obs,self.stamp())

    def test_wrong_order(self):
        obs=self.observed()
        obs[self.n],obs[self.n+1]=obs[self.n+1],obs[self.n]
        self.assertRaises(ValueError,classify,self.plan,obs,self.stamp())
        self.assertRaises(ValueError,classify,self.plan,self.observed()[:-1],self.stamp())

    def test_already_complete(self):
        self.assertFalse(eligible(self.stamp(240)))
        self.assertRaises(ValueError,verified,self.plan,dict(self.stamp(240),allowed=True),b''.join(self.raw))

    def test_digest(self):
        self.assertRaises(ValueError,verified,self.plan,self.stamp(),b''.join(reversed(self.raw)))
        self.assertRaises(ValueError,verified,self.plan,self.stamp(),b''.join(self.raw[:self.n-1]))

    def test_closed(self):
        x=dict(self.stamp(),reason='resource',allowed=False)
        self.assertRaises(ValueError,classify,self.plan,self.observed(),x)
        self.assertEqual(len(classify(self.plan,self.observed()[:self.n],x)[1]),0)


if __name__=='__main__':unittest.main()
