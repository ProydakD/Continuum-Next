from pathlib import Path
import copy
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
from last_gap import HANDS,compare,distribution,paired


class Gap(unittest.TestCase):
    def test_paired_uncertainty(self):
        block=[dict.fromkeys(HANDS,1) for i in range(8)]
        block[0]['D0']=0
        prior=copy.deepcopy(block)
        result=compare(block,0)
        self.assertEqual(block,prior)
        self.assertEqual(result['D_vs_empty_if_missing'],[0.,12.5])
        self.assertEqual(result['original']['D-D10']['pp'],0.)
        self.assertEqual(result['original']['D-D0']['n'],8)
        self.assertEqual(result['without_position']['D-C']['n'],7)

    def test_not_optimistic(self):
        base=dict.fromkeys(HANDS,0)
        other=dict(base,D0=1)
        self.assertEqual(compare([other,base],1)['D_vs_empty_if_missing'],[-100.,-50.])

    def test_anomalies(self):
        with self.assertRaises(ValueError):paired([{'D':1}])
        with self.assertRaises(ValueError):compare([dict.fromkeys(HANDS,1)]*2,0)
        with self.assertRaises(ValueError):paired([dict.fromkeys(HANDS,2)])
        with self.assertRaises(ValueError):distribution([-1,1])

    def test_rank(self):
        self.assertEqual(distribution(range(20,0,-1)),
                         dict(n=20,min_ms=1,median_ms=10.5,p95_ms=19,max_ms=20))


if __name__=='__main__':unittest.main()
