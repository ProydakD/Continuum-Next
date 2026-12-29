"""Границы неизвестного расхода, без подстановки потерянных сумм."""
import sys
import unittest
from fractions import Fraction
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
import limits
from facts import MONEY_SCALE


def unit(value,accepted,full=True):
    return dict(complete=full,minimum=Fraction(value) if value is not None else None,accepted=accepted)


def receipt(t,mode=0):
    input_=None if mode==2 else 1000
    return dict(step=t,accepted=int(not mode),elapsed=360000,
          completed_meter=not mode,recorded=dict(input=input_,output=10 if input_ else None,
                            cached=500 if input_ else None,shadow=46000 if input_ else None))


class Coverage(unittest.TestCase):
    def test_equal_known(self):
        self.assertTrue(limits.barrier(unit(6,3),unit(10,5),100)['resource_condition'])
        self.assertFalse(limits.barrier(unit(6,3),unit(10,5),85)['resource_condition'])

    def test_both_missing(self):
        p=limits.barrier(unit(12,2,False),unit(10,3,False),100)
        self.assertEqual(p['slope'],1.5)
        self.assertEqual(p['at_d_floor'],8)
        self.assertIsNone(p['resource_condition'])

    def test_one_missing(self):
        a,b=unit(9,3,False),unit(4,2)
        self.assertFalse(limits.barrier(a,b,100)['resource_condition'])
        self.assertTrue(limits.barrier(b,a,100)['resource_condition'])
        self.assertIsNone(limits.barrier(unit(3,3,False),b,100)['resource_condition'])
        self.assertIsNone(limits.barrier(b,unit(3,3,False),100)['resource_condition'])

    def test_not_measurable(self):
        for d,x in [(unit(4,0),unit(9,1)),(unit(6,3),unit(1,0)),(unit(1,1),unit(0,1)),
                    (unit(None,1),unit(9,1))]:
            self.assertIsNone(limits.barrier(d,x,100))

    def test_no_invented_price(self):
        result=limits.cost([receipt(1,2)],'shadow')
        self.assertEqual(result['missing'],1)
        self.assertIsNone(result['minimum'])
        self.assertFalse(result['complete'])

    def test_no_censored_time_loss(self):
        group=[receipt(i+1,i) for i in range(3)]
        self.assertEqual(limits.cost(group,'seconds'),dict(total=3,known=3,partial=0,missing=0,
                                                  minimum=1080,accepted=1,complete=True))
        self.assertEqual(limits.cost(group,'tokens'),dict(total=3,known=1,partial=1,missing=1,
                                                  minimum=2020,accepted=1,complete=False))
        self.assertEqual(limits.cost(group,'shadow')['minimum'],Fraction(92000,MONEY_SCALE))

    def test_cached_is_subset(self):
        values=limits.subset([receipt(1)],12000,Fraction(3,10))
        self.assertEqual(values['shadow'],0.0046)
        self.assertEqual(values['no_cache'],0.0084)
        self.assertEqual(values['reinstall'],0.001)
        self.assertEqual(values['server'],0.03)
        self.assertEqual(limits.subset([receipt(2)],12000,Fraction(3,10))['reinstall'],0)

    def test_common_success_and_failures(self):
        observations=[(receipt(1),receipt(1,1)),(receipt(2),dict(receipt(2),accepted=0)),(receipt(3),receipt(3))]
        r=limits.bundle(observations,'B',{'d':12000},Fraction(3,10))
        self.assertEqual(r['n'],3)
        common=r['complete_shadow_pairs']
        self.assertEqual(common['n'],2)
        self.assertEqual(common['steps'],[2,3])
        self.assertFalse(common['contains_launch'])
        self.assertEqual(common['percent_difference_per_success']['shadow'],50)


if __name__=='__main__':unittest.main()
