"""Технические проекции ID из замороженного плана, без заявок и результатов."""
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
from time_membership import membership
from facts import rows,sha,data


class Composition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan=rows(ROOT/'reg/hist02/plan.jsonl')
        cls.lines=[data({k:r[k] for k in ('id','snapshot','task','judge')})+b'\n' for r in cls.plan]
        cls.stream=b''.join(cls.lines)

    def cut(self,n,allowed=False):
        count=sum(p['wave']<=n for p in self.plan)
        return dict(wave=n,allowed=allowed,sealed=count,files={'sealed.jsonl':sha(b''.join(self.lines[:count]))},
                    anchor={'head':'0'*64})

    def test_from_recovery_to_full(self):
        for i in [165,222,230,231,232,233,238,240]:
            result=membership(self.plan,self.stream,self.cut(i),'second')
            self.assertEqual(result['ready'],i>=232)
            self.assertEqual(set(result['counts'].values()),{min(200,i-32)})
        self.assertEqual(membership(self.plan,self.stream,self.cut(232,True),'second')['reconstructed'],40)

    def test_first_and_second_permissions_are_different(self):
        first=self.cut(231,True)
        self.assertEqual(membership(self.plan,self.stream,first,'first')['sealed'],1027)
        with self.assertRaisesRegex(ValueError,'not ready'):
            membership(self.plan,self.stream,first,'second')

    def test_swap_arms_preserving_id_and_count(self):
        for i,changes in ((0,dict(arm='U')),(1028,dict(role='probe')),(1079,dict(arm='U'))):
            plan=self.plan.copy()
            plan[i]=plan[i]|changes
            with self.assertRaises(ValueError):membership(plan,self.stream,self.cut(240),'second')

    def test_unrelated_pair_same_count_bad_prefix(self):
        stream=self.lines.copy()
        stream[0],stream[1]=stream[1],stream[0]
        stamp=self.cut(232)
        stamp['files']['sealed.jsonl']=sha(b''.join(stream[:stamp['sealed']]))
        with self.assertRaisesRegex(ValueError,'prefix'):
            membership(self.plan,b''.join(stream),stamp,'second')


if __name__=='__main__':unittest.main()
