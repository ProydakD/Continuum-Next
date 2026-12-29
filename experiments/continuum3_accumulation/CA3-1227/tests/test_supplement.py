"""Границы дополнительного суда: неполнота, смешанные итоги и отсутствие подмены критерия."""
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
from facts import digest
import supplement as m


class Secondary(unittest.TestCase):
    def setUp(self):
        self.link={'id':'p','step':1,'run':'hist02','status':'judged','judge':'j','lock':'lock'}
        self.checks=[dict(index=i,group='k',use=u,reference=r) for i,(u,r) in enumerate((
            ('activation','accept'),('retained','clean'),('rejection','reject'),('scope','reject'),
            ('activation','fixed'),('technical',None),('reference_gap','accept'),('retained','clean')))]
        self.mask=[dict(panel='pairs',script='script',checks=self.checks)]

    def receipt(self,states=None):
        rows=[] if states is None else [
            dict(index=c['index'],group=c['group'],use=c['use'],exact_fix=c['reference']=='fixed',state=s)
            for s,c in zip(states,[c for c in self.checks if m.targets(c)],strict=True)]
        main=dict(panel='pairs',script='script',checks=rows,stable=states is not None,
                  evidence=[digest('test')]*2,technical=states is None or 'technical' in states)
        result=dict(step=1,edit='e',judge='j',report_sha='lock',panels=[main])
        obj=dict(source=self.link,edit='e',elapsed_ms=1,calls=2,result=result,focus=None)
        obj['link']=digest(obj)
        return obj

    def evaluate(self,record):
        return m.verify(record,self.link,self.mask,None,'e')

    def test_all_match(self):
        r=self.evaluate(self.receipt(['match']*6))
        self.assertEqual(set(r),{'activation','retained','rejection','scope','exact_fix'})
        self.assertEqual(set(r.values()),{'match'})

    def test_unstable(self):
        self.assertEqual(set(self.evaluate(self.receipt()).values()),{'unknown'})

    def test_technical(self):
        values=['technical','technical','different','dialect_change','match','different']
        r=self.evaluate(self.receipt(values))
        self.assertEqual(r,dict(activation='unknown',retained='different',rejection='different',
                                scope='different',exact_fix='match'))

    def test_no_scope_in_activation(self):
        with self.assertRaises(ValueError):self.evaluate(self.receipt(['dialect_change']+['match']*5))

    def test_changed_projection(self):
        r=self.receipt(['match']*6)
        r['result']['panels'][0]['stable']=False
        with self.assertRaises(ValueError):self.evaluate(r)

    def test_empty_submission(self):
        self.link.update(status='timeout')
        obj=dict(source=self.link,edit='e',elapsed_ms=0,calls=0,result=None,focus=None)
        obj['link']=digest(obj)
        self.assertEqual(set(self.evaluate(obj).values()),{'not_submitted'})
        with self.assertRaises(ValueError):self.evaluate(self.receipt(['match']*6))

    def test_wrong_judge(self):
        obj=self.receipt()
        obj['result']['judge']='other'
        obj['link']=digest({k:v for k,v in obj.items() if k!='link'})
        with self.assertRaises(ValueError):self.evaluate(obj)

    def test_repeated_js(self):
        mask={'probes':'a','assertions_only':True}
        positive=dict(**mask,mask='lock',step=1,status='pass',total=5,observed=digest('a'),issues=[])
        negative=dict(positive,status='fail',observed=digest('b'),issues=[dict(status='fail')])
        self.assertEqual(m.js_check([positive]*2,mask,self.link),dict(strict='match',assertions_only='match'))
        self.assertEqual(m.js_check([negative]*2,mask,self.link)['strict'],'different')
        self.assertEqual(m.js_check([negative,positive],mask,self.link)['strict'],'unknown')

    def test_review_is_not_rejection(self):
        mask={'probes':'a','assertions_only':False}
        js=dict(**mask,mask='lock',step=1,status='review',total=5,observed=digest('a'),issues=[dict(status='review')])
        self.assertEqual(m.js_check([js]*2,mask,self.link),{'strict':'unknown'})

    def test_js_nondeterminism(self):
        mask={'probes':'a','assertions_only':False}
        js=dict(**mask,mask='lock',step=1,status='pass',total=5,observed=digest('a'),issues=[])
        self.assertEqual(m.js_check([js,dict(js,observed=digest('other'))],mask,self.link),{'strict':'unknown'})

    def test_scope_and_strata(self):
        rows=[dict(role='main',kind='scope',step=1,arm=a,state=t,accepted=y) for a,t,y in
             [('B','different',1),('D','match',1),('A','unknown',1),('C','not_submitted',0)]]
        rows.append(dict(role='rebuild',kind='scope',step=1,arm='D10',state='different',accepted=0))
        result={r['band']:r for r in m.summary('hist02',rows)}
        self.assertEqual(set(result),{'main','systematic50','rebuild'})
        pair=result['main']['paired']
        self.assertEqual(pair['D-B']['both_accepted']['D_only_match'],1)
        self.assertEqual(pair['D-C']['all_pairs']['incomplete'],1)
        self.assertEqual(pair['D-C']['both_accepted']['n'],0)
        self.assertEqual(pair['D-A']['both_accepted']['unknown'],1)
        self.assertEqual(result['rebuild']['arms']['D10']['accepted']['n'],0)
        self.assertNotIn('D10',result['main']['arms'])

    def test_duplicate(self):
        row=dict(role='main',kind='scope',step=1,arm='B',state='different',accepted=1)
        with self.assertRaises(ValueError):m.summary('hist02',[row,row])


if __name__=='__main__':unittest.main()
