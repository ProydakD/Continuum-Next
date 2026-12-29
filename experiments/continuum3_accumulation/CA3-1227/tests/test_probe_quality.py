"""Проверки маски, двух квитанций и границ совместного успеха на единых парах."""
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
from facts import digest
import probe_quality as q


def answer(status='pass',char='a'):
    return dict(status=status,total=1,observed=None if status=='technical' else char*64,
                issues=[] if status=='pass' else [dict(status=status,case=1,tag='focus',reason='value')])


def detail(a,b,step=200,slot=1,selected=True):
    return [dict(step=step,slot=slot,stratum='reuse',arm=arm,id=(str(step)+'-'+str(slot)+'-'+arm),
                 selected=selected,probes='a'*64,accepted=v[0],additional=v[1]) for arm,v in [('D',a),('D10',b)]]


class Recheck(unittest.TestCase):
    def setUp(self):
        self.mask=dict(tags=['focus'],selected=True,probes='b'*64)
        self.link=dict(status='judged',selected=True,probes='b'*64)

    def packet(self,*ans):
        row=dict(source=self.link,edit='x',answers=list(ans),times=[],receipts=[],durations=[],elapsed_ms=0)
        for n,a in enumerate(ans,1):
            t=10+n
            sig=digest(dict(source=self.link,edit='x',attempt=n))
            row['times'].append(t)
            row['durations'].append(1)
            row['elapsed_ms']+=1
            row['receipts'].append(digest(dict(assignment=sig,answer=a,utc_start_ms=t,elapsed_ms=1)))
        row['link']=digest(row)
        return row

    def result(self,*ans):
        return q.verify(self.packet(*ans),self.link,self.mask,'x')

    def test_two_equal(self):
        for status in ('pass','fail','technical','review'):
            self.assertEqual(self.result(answer(status),answer(status)),status)

    def test_disagree_same_decision(self):
        self.assertEqual(self.result(answer(),answer(char='b')),'unstable')

    def test_one_missing(self):
        for responses in [[],[answer()],[answer()]*3]:
            with self.assertRaises(ValueError):self.result(*responses)

    def test_refusal_still_measured(self):
        self.link['status']='refused'
        self.assertEqual(self.result(answer('fail'),answer('fail')),'fail')

    def test_no_execution_when_incomplete(self):
        for mode in ('lost','infra','invalid','timeout'):
            self.link['status']=mode
            self.assertEqual(self.result(),'not_submitted')
            with self.assertRaises(ValueError):self.result(answer(),answer())

    def test_not_selected(self):
        self.mask['selected']=self.link['selected']=False
        self.assertEqual(self.result(),'not_selected')
        with self.assertRaises(ValueError):self.result(answer(),answer())

    def test_issue_contradiction(self):
        for key,bad in [('issues',[]),('status','pass'),('total',0),('observed',None)]:
            v=answer('fail')
            v[key]=bad
            with self.assertRaises(ValueError):self.result(v,v)

    def test_attempt_binding(self):
        for k in ('times','receipts','durations'):
            p=self.packet(answer(),answer())
            del p['link']
            p[k].reverse()
            if k=='durations':p[k]=[2,0]
            p['link']=digest(p)
            with self.assertRaises(ValueError):q.verify(p,self.link,self.mask,'x')

    def test_mark_validation(self):
        for k,v in [('case',0),('tag','foreign'),('status','pass'),('reason','unprinted reason here')]:
            a=answer('fail')
            a['issues'][0][k]=v
            with self.assertRaises(ValueError):q.verify_answer(a,['focus'])
        v=answer('review')
        v['issues']*=2
        with self.assertRaises(ValueError):q.verify_answer(v,['focus'])

    def test_zero_before_binding_is_technical_only(self):
        a=dict(status='technical',total=0,observed=None,
               issues=[dict(case=0,tag='run',status='technical',reason='binding')])
        self.assertEqual(self.result(a,a),'technical')
        a['status']='pass'
        with self.assertRaises(ValueError):self.result(a,a)

    def test_original_registration(self):
        for run in q.ROLES:
            cards,reg=q.enrollment(ROOT,run)
            self.assertEqual(len(cards),40)
            self.assertEqual(set(cards),set(reg))


class Pairs(unittest.TestCase):
    def test_forced_change(self):
        items=detail((1,'fail'),(1,'pass'))
        x=q.contrast(items,'D10')
        self.assertEqual((x['n'],x['primary_pp'],x['confirmed_pp'],x['forced_changes']),(1,0,-100,[1]))

    def test_technical_both(self):
        compared=q.contrast(detail((1,'technical'),(1,'unstable')),'D10')
        self.assertEqual((compared['low_pp'],compared['high_pp']),(-100,100))
        self.assertEqual(compared['possible_changes'],[1])

    def test_cannot_restore_rejected(self):
        compared=q.contrast(detail((0,'pass'),(0,'technical')),'D10')
        self.assertEqual((compared['low_pp'],compared['high_pp']),(0,0))
        self.assertRaises(ValueError,q.outcomes,dict(accepted=1,additional='not_submitted'))

    def test_only_complete_selected_pairs(self):
        items=detail((0,'pass'),(1,'pass'))+detail((1,'pass'),(0,'fail'),slot=2)[:1]
        items+=detail((1,'not_selected'),(0,'not_selected'),slot=3,selected=False)
        x=q.summarize(items)
        self.assertEqual(x['total']['D']['n'],2)
        self.assertEqual(x['total']['D']['reached'],3)
        self.assertEqual(x['steps']['200']['paired']['H']['n'],1)
        self.assertEqual(x['steps']['200']['paired']['H']['primary_pp'],-100)
        self.assertIsNone(x['steps']['200']['paired']['M']['primary_pp'])
        self.assertIsNone(x['growth'])

    def test_growth_bounds(self):
        items=detail((1,'review'),(0,'not_submitted'),50)+detail((0,'fail'),(1,'technical'))
        x=q.summarize(items)['growth']
        self.assertEqual((x['primary_pp'],x['confirmed_pp'],x['low_pp'],x['high_pp']),(-200,0,-200,0))

    def test_no_pseudoreplication(self):
        items=detail((0,'pass'),(1,'pass'))
        self.assertRaises(ValueError,q.summarize,items+items)
        items[1]['probes']='b'*64
        self.assertRaises(ValueError,q.summarize,items)

    def test_empty_prefix(self):
        s=q.summarize([])
        self.assertIsNone(s['growth'])
        self.assertTrue(all(v['reached']==0 for v in s['steps'].values()))


if __name__=='__main__':unittest.main()
