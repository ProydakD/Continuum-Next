from pathlib import Path
import sys
import unittest
from itertools import product
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
from ordinal import assessment,bounds,order


class Prefixes(unittest.TestCase):
    def test_strict_cost(self):
        d={'ok':[2,2],'stale':[0,0],'tokens':[100,100]}
        self.assertEqual(order(d,d,'tokens')['result'],'fails')
        self.assertEqual(order(d,dict(d,stale=[0,None],tokens=[101,None]),'tokens')['result'],'meets')
        self.assertEqual(order(d,dict(d,tokens=[100,None]),'tokens')['result'],'unknown')
        self.assertEqual(order(dict(d,tokens=[101,None]),d,'tokens')['result'],'fails')
        self.assertEqual(order(dict(d,ok=[1,2]),dict(d,tokens=[110,110]),'tokens')['result'],'unknown')

    def test_unresolved_not_zero(self):
        rec=dict(role='main',accepted=1,human=dict(critical=None,stale=None),recorded=dict(input=250,output=22,shadow=143),
                 step=1,elapsed=10,completed_meter=False)
        self.assertEqual(bounds([rec])[0],dict(step=1,ok=[0,1],stale=[0,None],elapsed=[10,10],
                                               tokens=[272,None],shadow=[143,None]))

    def test_order_on_bounded_sets(self):
        intervals=[(0,0),(0,1),(1,1),(1,2)]
        for a,b,q1,q2,s1,s2 in product(intervals,repeat=6):
            obs=order(dict(tokens=a,ok=q1,stale=s1),dict(tokens=b,ok=q2,stale=s2),'tokens')
            possible={x<y and u>=v and w<=z for x,y,u,v,w,z in product(a,b,q1,q2,s1,s2)}
            expected='unknown' if len(possible)==2 else 'meets' if True in possible else 'fails'
            self.assertEqual(obs['result'],expected)

    def test_horizon(self):
        row=lambda i,s:dict(step=i,result=s,original='unknown')
        items=[row(1,'unknown'),row(2,'meets'),row(3,'fails'),row(4,'unknown')]+[row(i,'meets')for i in range(5,201)]
        v=assessment(items)
        self.assertEqual(v['first_assured'],2)
        self.assertFalse(v['first_exact'])
        self.assertEqual(v['reversals'],[3])
        self.assertIsNone(assessment(items[:-1])['stable_assured'])
        self.assertEqual(v['stable_assured'],5)
        self.assertFalse(v['stable_exact'])
        items[3]=row(4,'fails')
        self.assertTrue(assessment(items)['stable_exact'])


if __name__=='__main__':unittest.main()
