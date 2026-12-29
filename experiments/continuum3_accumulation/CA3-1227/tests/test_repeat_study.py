from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
from repeat_study import ARMS,COUNTS,matrices,queue,verify,digest


class Verification(unittest.TestCase):
    def setUp(self):
        self.x={(k,q,a):1 for k in COUNTS for q in range(1,9) for a in ARMS}
        self.y=self.x.copy()
        self.a=dict(workers=1,period=1)
        self.r=dict(case=self.a,started_ms=1,elapsed_ms=1,success=1,reason='pass',results=['ok']*3)

    def test_incomplete(self):
        self.y.pop((200,8,'D10'))
        self.assertRaises(ValueError,matrices,self.x,self.y)

    def test_missing_is_not_zero(self):
        self.x[50,2,'A']=None
        self.assertRaises(ValueError,matrices,self.x,self.y)

    def test_pair_and_joint_filters(self):
        self.y[50,2,'D10']=0
        self.y[200,1,'A']=0
        self.y[200,3,'D']=0
        result=matrices(self.x,self.y)
        self.assertEqual(-25,result['G']['repeat'])
        self.assertEqual((-25,0),(result['G']['lo'],result['G']['hi']))
        self.assertEqual((7,6),tuple(len(result[k]['slots']) for k in ['H50','H200']))
        self.assertEqual(result['G']['common'],0)

    def test_no_slots(self):
        for k in list(self.y):self.y[k]=0
        g=matrices(self.x,self.y)['G']
        self.assertIsNone(g['common'])
        self.assertEqual((g['lo'],g['hi']),(-200,200))

    def test_trials(self):
        v=list(queue({(50,4,'A'):1,(50,4,'B'):2}))
        self.assertEqual([r['workers']for r in v],[1,1,3,3,3,3,1,1])
        self.assertEqual(len({digest(r)for r in v}),8)

    def test_contradiction(self):
        self.r.update(results=['ok','timeout','ok'])
        self.assertRaises(ValueError,verify,dict(self.r,digest=digest(self.r)),self.a)
        self.r.update(success=0,reason='unstable')
        verify(dict(self.r,digest=digest(self.r)),self.a)

    def test_drift(self):
        row=dict(self.r,digest=digest(self.r))
        row['started_ms']+=1
        self.assertRaises(ValueError,verify,row,self.a)

    def test_no_status(self):
        self.r.update(results=[],reason='candidate_error',success=0)
        verify(dict(self.r,digest=digest(self.r)),self.a)
        self.r.update(reason='pass',success=1)
        self.assertRaises(ValueError,verify,dict(self.r,digest=digest(self.r)),self.a)


if __name__=='__main__':unittest.main()
