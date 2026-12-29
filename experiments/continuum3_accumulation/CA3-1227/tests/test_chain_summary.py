from pathlib import Path
import itertools
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
from chain_summary import CHAIN,GROUPS,record,summarize


def case(arm,values,**other):
    r=dict(id=arm,arm=arm,role='main',step=15,slot=0,stratum='reuse',predecessors=[3],
           accepted=1,expert_chain=dict(zip(CHAIN,values)))
    return dict(r,**other)


class PathTests(unittest.TestCase):
    def test_exact_bounds(self):
        for x in itertools.product((0,1,None),repeat=5):
            allowed=[]
            for y in itertools.product((0,1),repeat=5):
                if all(i==j or i is None for i,j in zip(x,y)):
                    allowed.append((y+(0,)).index(0))
            got=record(case('D',x))
            self.assertEqual((got['completed'],got['possible']),(min(allowed),max(allowed)))

    def test_matching(self):
        items=[case(a,[1,1,None,1,1]) for a in GROUPS]
        r=summarize(items)
        self.assertEqual(r['by_group'][0]['all']['low'],[1,1,0,0,0])
        self.assertEqual(r['by_group'][0]['all']['high'],[1,1,1,1,1])
        self.assertEqual(r['by_group'][0]['all']['accepted_and_complete'],0)
        items[-1]['predecessors']=[1]
        with self.assertRaises(ValueError):summarize(items)

    def test_mixed_and_lag(self):
        for pred in ([1,2],[5],[6],[]):
            items=[case(a,[1]*5,predecessors=pred) for a in GROUPS]
            self.assertEqual(summarize(items)['excluded'],3)

    def test_unrelated(self):
        items=[case(a,[1]*5,stratum='unrelated') for a in GROUPS]
        d=summarize(items)['by_group'][2]
        self.assertEqual(d['all']['accepted_and_complete'],1)
        self.assertEqual(d['related']['n'],0)
        with self.assertRaises(ValueError):record(case('D',[2]*5))


if __name__=='__main__':unittest.main()
