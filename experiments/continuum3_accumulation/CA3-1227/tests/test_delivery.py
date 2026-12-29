"""Проверка переносимости, отрицательных контролей и независимого слоя. Не обращается к моделям или Docker."""
from copy import deepcopy
from pathlib import Path
import tempfile
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
import audit_diff
import book
import detail
import figures
import integrity
import judges
import population
import stats
from facts import CHAIN, RISK, emit, sha, load, rows, uniq


def rating(tag):
    return dict(id=tag,chain=dict.fromkeys(CHAIN,None),prior_ids=[],evidence='Test control',**dict.fromkeys(RISK,None))


class ExpertTests(unittest.TestCase):
    def setUp(self):
        self.tag='abcde'*4
        self.one={self.tag:rating(self.tag)}
        self.two=deepcopy(self.one)
        self.map={self.tag:'4'*64}

    def test_unknown_not_agreement(self):
        result,summary=judges.combine(self.one,self.two,{},self.map)
        self.assertIsNone(result[0]['critical'])
        self.assertEqual(summary['by_field']['critical']['joint_unknown'],1)

    def test_third_not_in_pair(self):
        self.one[self.tag]['stale']=1
        self.two[self.tag]['stale']=2
        third=deepcopy(self.one)
        third[self.tag]['stale']=3
        result,summary=judges.combine(self.one,self.two,third,self.map)
        self.assertIsNone(result[0]['stale'])
        self.assertIn('stale',result[0]['disputed'])
        self.assertEqual(summary['undecided_assignments'],1)

    def test_third_non_null_confirmation(self):
        self.one[self.tag]['stale']=1
        yes,_=judges.combine(self.one,self.two,self.one,self.map)
        no,_=judges.combine(self.one,self.two,self.two,self.map)
        self.assertEqual(yes[0]['stale'],1)
        self.assertIsNone(no[0]['stale'])

    def test_unlinked(self):
        v=self.one[self.tag]
        v['repeat_errors']=1
        v['error_opportunity']=1
        with self.assertRaises(ValueError):
            judges.validate_one(v,self.map)

    def test_invalid_prior(self):
        self.one[self.tag]['prior_ids']=[self.tag]
        with self.assertRaises(ValueError):
            judges.validate_one(self.one[self.tag],self.map)

    def test_changed_review_universe(self):
        with self.assertRaises(ValueError):
            judges.differences(self.one,{})


class RecountTests(unittest.TestCase):
    def test_unreported_extra_and_change(self):
        a=[dict(id='case',calls=4)]
        b=[dict(id='case',calls=5),dict(id='extra',calls=0)]
        result=audit_diff.measurement(a,b,{'n':1},{'n':2})
        self.assertFalse(result['agreement'])
        self.assertEqual(len(result['row_differences']),2)
        self.assertEqual(len(result['summary_differences']),1)

    def test_duplicate_audit_rejected(self):
        x=[{'id':'same'}]
        with self.assertRaises(ValueError):
            audit_diff.measurement(x,x+x,{},{})

    def test_no_fake_denominator(self):
        b=population.coverage()
        self.assertEqual(sum(r['goal'] for r in b),5400)
        self.assertFalse(any(r['issued'] for r in b))
        self.assertEqual(len(b),70)
        self.assertTrue(all('session' not in r and 'id' not in r and r['reason'] for r in b))

    def test_empty_inference(self):
        self.assertIsNone(stats.inference({})['qualifying_study'])
        one=stats.resample({'one':{'H200':100}})
        self.assertIsNone(one['metrics']['H200']['loo']['one'])
        self.assertIsNone(one['metrics']['H200']['percentile95'])

    def test_unissued_bound(self):
        report={'mode':'historical','probe_fragments':{},'latest':None,
                'intervals':{k:{'controls':None} for k in (10,25,50,100,200)}}
        values=book.effect_bounds(report)
        self.assertEqual(values['G'],[-200,200])
        self.assertEqual(values['Q'],[-100,100])

    def test_declared_reversal(self):
        a=[dict(step=i,ok=i,stale=0,full=None,shadow=100*i,tokens=50*i,elapsed=140*i) for i in range(1,4)]
        timeline={k:a for k in 'ABC'}
        timeline['D']=[dict(x,shadow=z) for x,z in zip(a,(80,220,260))]
        result=detail.route(timeline)
        self.assertEqual(result['D-B:shadow']['reversals'],[2])
        self.assertEqual(result['D-B:full']['periods'],[[1,3,'unknown']])

    def test_projection_linkage(self):
        summary,obs=stats.assess(ROOT,'cal1')
        self.assertEqual(summary['sealed'],4)
        folder=ROOT/'export/cal1'
        primaries=uniq(rows(folder/'primary.jsonl'))
        plan=uniq(rows(ROOT/'reg/cal1/plan.jsonl'))
        body=rows(folder/'lineage.jsonl')
        body[0]['prior_text']+=1
        with tempfile.TemporaryDirectory() as t:
            fake=Path(t)/'test.jsonl'
            fake.write_bytes(emit(body))
            with self.assertRaises(ValueError):
                detail.check_lineage(fake,obs,plan,primaries)


class DeliveryTests(unittest.TestCase):
    def test_unsafe(self):
        for val in ('/absolute','../private','a//b','./b','C:stream','a\\b','new.','private/v','raw/1','k/.env','k/link.pem'):
            with self.subTest(path=val), self.assertRaises(ValueError):
                integrity.candidate(val)

    def test_redaction(self):
        for fixture in (b'a' + bytes([64]) + b'example.test',b'Bearer '+b'X'*23,b'Z:'+b'/users/'+b'dummy/'):
            with self.assertRaises(ValueError):
                integrity.privacy('audit.txt',b'x'+fixture)

    def test_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            artifact=root/'a'
            artifact.write_bytes(b'correct')
            (root/'SHA256SUMS').write_text(sha(b'correct')+'  a\n',encoding='utf8')
            self.assertEqual(integrity.sums(root),1)
            artifact.write_bytes(b'wrong')
            with self.assertRaises(ValueError):
                integrity.sums(root)
            artifact.write_bytes(b'correct')
            (root/'unexpected').write_bytes(b'')
            with self.assertRaises(ValueError):
                integrity.sums(root)

    def test_calibration_figures(self):
        from xml.etree import ElementTree as ET
        report,obs=stats.assess(ROOT,'cal1')
        for s in figures.overview(report,obs).values():
            self.assertTrue(ET.fromstring(s).tag.endswith('svg'))
            self.assertNotIn(b'<script',s)
            self.assertNotIn(b'href=',s)


if __name__=='__main__':
    unittest.main()
