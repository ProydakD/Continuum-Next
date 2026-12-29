from pathlib import Path
import copy
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
import esl_local
import esl_recheck as review
from esl_samples import ORDER

H = 'a'*64
J = '9'*64


def inputs():
    states=[]
    for arm in ORDER:
        failed = int(arm in 'SC')
        states.append(dict(arm=arm,edit=H,accepted=1-failed,evidence=dict(
            contract_passed=1,failures=failed,check_sha256=J)))
    return [dict(step=8,issue=901,old=5,new=6,accepted=3,states=states)]


def trials(items, lose='A'):
    source = []
    for item,s,v,n in review.jobs(items):
        broken = s['arm'] in lose if v=='old' else not s['accepted']
        obs = dict(status='observed',runs=item[v],failed=int(broken),result=J,first=H if broken else None,
                   marks=[[1,'message',H]] if broken else [],vectors=int(v=='new'),passed=int(v=='new'))
        source.append(dict(review.coords(item,s,v,n),ms=n,start_ms=n,assets=H,observation=obs))
    return source


class TestSuites(unittest.TestCase):
    def test_loss_on_accepted_only(self):
        items=inputs()
        rec=trials(items)
        actual=review.assess(items,rec)
        self.assertEqual(len(rec),24)
        self.assertEqual(actual['eligible_controls'],{'++':1})
        self.assertEqual(actual['by_arm']['A']['accepted_lost'],1)
        self.assertEqual(actual['first_by_submission']['new'],dict(message=1))
        self.assertEqual(actual['split'][0]['arms']['C']['marks'],[[1,'message']])
        self.assertEqual(actual['by_arm']['C']['rejected_passed'],1)
        self.assertEqual(actual['old_loss_steps'],1)

    def test_not_comparable(self):
        items=inputs()
        a=review.assess(items,trials(items,lose='RA'))
        self.assertEqual(a['old_observed'],0)
        self.assertFalse(a['old_losses'])
        self.assertEqual(a['by_arm']['A']['accepted_not_comparable'],1)

    def test_receipt_mismatch(self):
        items=inputs()
        rec=trials(items)
        rec[-1]['observation']['result']=H
        a=review.assess(items,rec)
        self.assertEqual(a['excluded'],[[8,'D','new','receipt']])
        self.assertIsNone(a['split'][0]['arms']['D']['marks'])

    def test_pair_and_input_change(self):
        items=inputs()
        rec=trials(items)
        rec[2]['assets']=J
        rec[4]['observation']['result']=H
        rec[6]['observation']['runs']=2
        rec[8]['observation']=dict(status='container')
        a=review.assess(items,rec)
        self.assertEqual(a['old_observed'],0)
        self.assertEqual([x[-1] for x in a['excluded']],['unstable','unstable','coverage','container'])

    def test_marks(self):
        obs=trials(inputs())[4]['observation']
        for field,bad in [('marks',[[1,'surprise',H]]),('first',J),
                          ('marks',[[7,'end',H]]),('marks',[[0,'fix',H]]),('failed',0)]:
            with self.assertRaises(ValueError):
                review.validate(dict(obs,**{field:bad}))
        with self.assertRaises(ValueError):
            review.validate(dict(obs,failed=2,marks=obs['marks']*2))
        with self.assertRaises(ValueError):
            review.validate(dict(status='container',text='x'))

    def test_tampering(self):
        items=inputs()
        rec=trials(items)
        for key in ('step','arm','source','attempt','version','changes'):
            bad=copy.deepcopy(rec)
            bad[0][key]='x'
            with self.assertRaises(ValueError):
                review.assess(items,bad)
        with self.assertRaises(ValueError):
            review.assess(items,rec[:-2])

    def test_one_observer(self):
        before=b'0'+esl_local.MARKER+b'1'
        result=esl_local.instrument(before)
        self.assertEqual(result.replace(esl_local.OBSERVER,b''),before)
        self.assertNotIn(b'\n',esl_local.OBSERVER)
        for v in (b'',before+before):
            with self.assertRaises(ValueError):
                esl_local.instrument(v)


if __name__=='__main__':unittest.main()
