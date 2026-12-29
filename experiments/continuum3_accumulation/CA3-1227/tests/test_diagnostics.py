"""Проверки вспомогательных разрезов. Только искусственные данные и ранее закрытые квитанции."""
from collections import Counter
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
import basis,checkpoints,compatibility,finish_diagnostics,offline_repeat,operations_log,paired_preservation,retention
from facts import digest,read_run


def sample(status='assessed',n=3,ok=3):
    body=dict(status=status,n=n,ok=ok)
    return dict(body,body=digest(body))


def old(t,arm,ok,legacy,known):
    return dict(step=t,slot=0,arm=arm,accepted=ok,old_pass=legacy,known=known,both=ok*legacy,
                unresolved_accepted=int(ok and not known))


class PriorBehavior(unittest.TestCase):
    def test_partial_or_mismatched_trials(self):
        for trials in ([sample()]*2,[sample()]*4,[sample(n=2)]*3,[sample(ok=4)]*3):
            with self.assertRaises(ValueError):
                compatibility.classify(trials,3)

    def test_stability(self):
        self.assertEqual(compatibility.classify([sample()]*3,3),'passes')
        self.assertEqual(compatibility.classify([sample(ok=2)]*3,3),'mismatch')
        self.assertEqual(compatibility.classify([sample(),sample(),sample(ok=2)],3),'unstable')
        # Одинаковая сумма попаданий при разных исходах отдельных строк не означает стабильность.
        self.assertEqual(compatibility.classify([sample(ok=2)]*2+[dict(sample(ok=2),body='other')],3),'unstable')

    def test_unknown_is_not_a_regression(self):
        self.assertEqual(compatibility.classify([sample(status='infrastructure')],3),'infra')
        self.assertEqual(compatibility.classify([sample(status='timeout')]*3,3),'timeout')
        self.assertEqual(compatibility.classify([sample(status='control')]*3,3),'control')
        self.assertEqual(compatibility.classify([sample(status='import')]*3,3),'runtime')

    def test_same_subset_and_uncertainty(self):
        data=[old(1,'D',1,1,1),old(1,'B',1,1,1),old(2,'D',1,0,0),old(2,'B',1,1,1),
              old(3,'D',0,1,1),old(4,'B',0,1,1)]
        x=paired_preservation.compare(data,'D','B')
        self.assertEqual(x['accepted']['n'],2)
        self.assertEqual(x['accepted']['pp'],0)
        self.assertEqual(x['both']['pp'],-50)
        self.assertEqual(x['old_exam']['n'],1)
        self.assertEqual(x['both_bounds'],[-50,0])

    def test_no_test_at_denominator_zero(self):
        x=paired_preservation.compare([old(1,'D',0,0,0),old(2,'B',1,1,1)],'D','B')
        self.assertIsNone(x['accepted']['pp'])
        self.assertEqual(x['both_bounds'],[None,None])

    def test_old_pass_does_not_restore_primary_failure(self):
        x=paired_preservation.compare([old(2,'D',0,1,1),old(2,'B',1,0,1)],'D','B')
        self.assertEqual(x['accepted']['pp'],-100)
        self.assertEqual(x['old_exam']['pp'],100)
        self.assertEqual(x['both']['pp'],0)


class Attachment(unittest.TestCase):
    def test_unchanged_files_not_equal_to_preserved_solution(self):
        x=retention.contrast({'a':'1','b':'2'},{'a':'1','b':'3'},{'b':'4'})
        self.assertEqual((x['same'],x['changed'],x['all_post_equal'],x['all_input_equal']),(1,1,False,False))

    def test_missing_is_not_change(self):
        x=retention.contrast({'a':'1','b':'2'},{'b':'4','c':'3'},{'a':'5','b':'4'})
        self.assertEqual((x['added'],x['removed'],x['any_missing'],x['all_post_equal']),(1,1,True,False))
        self.assertEqual(x['early_targets'],Counter(missing=1,official_change=1))

    def test_exact_solution(self):
        x=retention.contrast({'a':'1'},{'a':'2','b':'3'},{'a':'2'})
        self.assertEqual((x['all_post_equal'],x['all_input_equal']),(True,False))

    def test_unchanged_lag_boundary(self):
        x=retention.contrast({'a':'1'},{'a':'2'},{'a':'2'})
        y=retention.aggregate([dict(kind='main',age=k,stratum='reuse',**x) for k in (9,10,11)])
        self.assertEqual(y['main>10']['pairs'],1)
        self.assertEqual(y['main<=10']['pairs'],2)

    def test_surfacing_is_not_text(self):
        q=dict(task='x',file='p',step=1,by='old',index=8,valid=True,condition='condition',proposed=False)
        m=dict(id='new',hits=[dict(call=2,token='k',by='old',tag='prior',header_bytes=15,
                                   text_bytes=0,action='recheck')])
        o=dict(id='new',ancestors=[1])
        entry=dict(id='new',step=12,events=[dict(index=2,name='continuum_context',error=False,
                                                conditions='condition',tasks=[dict(key='k')])])
        data=basis.compare({'k':[q]},entry,m,{(1,0):{'p':'1'}},o,{},dict(p='1'))
        exp,=data['pairs']
        self.assertEqual((exp['head'],exp['text'],exp['lag'],exp['target'],exp['state']),(1,0,11,True,'same_input'))
        m['hits'][0]['tag']='current_write'
        new=basis.compare({'k':[q]},entry,m,{(1,0):{'p':'1'}},o,{},dict(p='1'))
        self.assertEqual(new['pairs'][0]['indices'],[])

    def test_ambiguous_marker(self):
        x=basis.compare({'z':[{},{}]},dict(id='new',events=[]),dict(hits=[]),{},dict(),{},dict())
        self.assertEqual((x['ambiguous_ids'],x['pairs']),(1,[]))


class OperationIntegrity(unittest.TestCase):
    def test_no_secret_diagnostic(self):
        message={'isError':True,'content':[{'text':'Error: Conflict: unusable conclusion label: conditions_different, private'}]}
        report=finish_diagnostics.categorize(message)
        self.assertEqual(report['codes'],['conditions_different','unmapped'])
        self.assertNotIn('private',str(report))
        self.assertNotIn('label',str(report))

    def test_conflict_not_revision_by_default(self):
        msg={'isError':True,'content':[{'text':'Error: Conflict: other case'}]}
        self.assertEqual(finish_diagnostics.categorize(msg)['category'],'unspecified')
        msg['content'][0]['text']='Tool: Conflict: task must have a live lease owned by this actor'
        self.assertEqual(finish_diagnostics.categorize(msg)['category'],'lease')

    def test_current_anchors(self):
        for run in ['cal1','ref1']:
            _,obs,_=read_run(ROOT,run)
            all_=checkpoints.waves(ROOT,run,obs)
            v=checkpoints.resume_point(run,all_)
            self.assertEqual((v['state'],v['closed'],v['next_barrier']),('complete',4,None))
            self.assertEqual(v['last_anchor']['events'],20)
            tools=operations_log.summarize(ROOT,run,obs)
            self.assertEqual(tools['series']['main:A']['memory_not_called'],1)
            counts=offline_repeat.report(ROOT,run)['counts']
            self.assertEqual((counts['compared'],counts['same']),(4,4))

    def test_partial_quarantined(self):
        capture=dict(wave=1,step=1,slot=0,count=2,anchor=None,status={'planned':1,'issued':1},
                     profiles=[dict(id='x1',state='issued'),dict(id='x2',state='planned')])
        c=checkpoints.resume_point('test',[capture])
        self.assertEqual(c['manual_reconciliation'],['x1'])
        self.assertEqual(c['state'],'quarantine')


if __name__=='__main__':unittest.main()
