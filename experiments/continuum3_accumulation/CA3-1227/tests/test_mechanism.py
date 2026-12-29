"""Регрессии анализа на схемах D, не проверка самого продукта."""
import copy
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
import factorial as f
import task_costs as tc
from facts import rows


def step(op,**options):
    item=dict(index=1,key='x',operation=op,result='ok',revision=1,state='open',claims=[],
        requested=['a'],expected=1,declared='unset',version='current',provided_conditions=True,
        unverified=False,elapsed_ms=1)
    item.update(options)
    return item


def claim(name,declared='unset',parents=()):
    return dict(id=name,declared=declared,parents=list(parents))


class TaskUse(unittest.TestCase):
    def test_explicit_false_overrides(self):
        self.assertEqual(tc.policy(True,{'a':claim('a',False)},['a']),('ordinary','ordinary'))

    def test_explicit_claim_overrides(self):
        self.assertEqual(tc.policy(False,{'a':claim('a',True)},['a']),('complete','complete'))

    def test_requires_distinguished(self):
        claims={'a':claim('a',False,['b']),'b':claim('b',True)}
        self.assertEqual(tc.policy(False,claims,['a']),('ordinary','complete'))
        self.assertEqual(tc.policy(False,claims,['a','b']),('complete','complete'))

    def test_unknown_and_carried_not_control(self):
        self.assertEqual(tc.policy(tc.UNKNOWN,{},['a']),('carried','carried'))
        self.assertEqual(tc.policy(False,{},['a']),('unknown','unknown'))
        self.assertEqual(tc.policy(False,{},[]),('empty','empty'))

    def test_uncommitted_not_inherited(self):
        log=[step(tc.CREATE),step('checkpoint',result='invalid',claims=[claim('a',True)]),
             step(tc.FINISH,result='conflict',claims=[claim('a')]),
             step(tc.FINISH,result='invalid'),step(tc.FINISH,claims=[claim('a',True)])]
        result=list(tc.attempts(log))
        self.assertEqual([x['direct'] for x in result],['ordinary','unknown','complete'])
        self.assertEqual([x['retry'] for x in result],[False,True,True])

    def test_active_revision(self):
        log=[step(tc.CREATE),step('claim',revision=2,state='active'),
            step(tc.FINISH,expected=2,result='conflict'),step(tc.FINISH,expected=1,result='conflict')]
        self.assertEqual([r['active_revision'] for r in tc.attempts(log)],[True,False])

    def test_separate_targets(self):
        log=[step(tc.CREATE,declared=True),step('checkpoint',claims=[claim('a')]),
             step(tc.FINISH,key='y'),step(tc.FINISH)]
        self.assertEqual([r['direct'] for r in tc.attempts(log)],['carried','complete'])

    def test_duplicate_bindings_unknown(self):
        d=tc.union_claims({'b':claim('b')},[claim('b',True)])
        self.assertEqual(tc.policy(True,d,['b']),('unknown','unknown'))

    def test_declaration_input_types(self):
        self.assertEqual(tc.option({'complete_basis':'false'}),'invalid')
        self.assertEqual(tc.option({}),'unset')
        self.assertIs(tc.option({'complete_basis':False}),False)


def row(slot,visible,use):
    return dict(slot=slot,accepted=True,complete=True,visible=visible,
                usable=use,action='use' if use else 'recheck',reasons=[] if use else ['stale'])


class TraceFactor(unittest.TestCase):
    def setUp(self):
        self.previous=dict(sources=[dict(slot=1,sha256='one'),dict(slot=2,sha256='two')])
        self.state={1:'one',2:'different'}
        self.observed=[row(1,True,True),row(2,False,False)]

    def test_subset(self):
        r=f.classify(self.previous,self.state,self.observed,True,True)
        self.assertEqual((r['available'],r['subset'],r['hidden']),(0,1,0))
        self.assertEqual((r['identical_files'],r['identical'],r['stale_text']),(1,0,0))

    def test_stale_must_not_disappear(self):
        self.observed[1]['visible']=True
        r=f.classify(self.previous,self.state,self.observed,True,True)
        self.assertEqual((r['stale_text'],r['available'],r['action_text_disagreement']),(1,0,1))

    def test_changed_available(self):
        r=f.classify(self.previous,self.state,[row(1,True,True),row(2,True,True)],True,True)
        self.assertEqual((r['stale_text'],r['available'],r['changed_available']),(1,1,1))

    def test_same_not_available(self):
        r=f.classify(self.previous,{1:'one',2:'two'},self.observed,True,True)
        self.assertEqual((r['identical_not_available'],r['matching_unavailable']),(1,1))

    def test_missing_source(self):
        r=f.classify(self.previous,{1:'one'},self.observed,True,True)
        self.assertEqual((r['missing_files'],r['stale_text']),(1,0))

    def test_crossed_source(self):
        with self.assertRaises(ValueError):
            f.classify(self.previous,self.state,self.observed[::-1],True,True)

    def test_wrong_setting(self):
        with self.assertRaises(ValueError):
            f.classify(self.previous,self.state,self.observed,True,False)

    def test_check_arm_and_time(self):
        seq=list(f.frames(ROOT))[:3]
        src=ROOT/'export/factorial/smoke2/complete_watch.jsonl'
        original=rows(src)
        f.cell_totals(original,seq,(3,),'complete_watch')
        for where,key,value in [(0,'cell','ordinary'),(1,'setup_us',1),(1,'write_us',-5),(2,'queries',[])]:
            changed=copy.deepcopy(original)
            changed[where][key]=value
            with self.assertRaises(ValueError):
                f.cell_totals(changed,seq,(3,),'complete_watch')


if __name__=='__main__':unittest.main()
