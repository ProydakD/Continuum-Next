from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
from public_scoring import classify,contrast,validate_request
from transmission import validate


class PublicReports(unittest.TestCase):
    def group(self,before,after,mode='complaint'):
        def example(value):
            return dict(observed=[value],script='runner',source=dict(n=1,mode=mode,step=12,earlier=2,
                                                                 source_issue=854,guard=False))
        return list(contrast(dict(input=example(before),reference=example(after))))[0]['qualification']

    def test_control(self):
        self.assertEqual(self.group('reject','ok'),'separating')
        self.assertEqual(self.group('ok','ok'),'also_passes')
        self.assertEqual(self.group('ok','ok','preserved'),'retained')
        self.assertEqual(self.group('reject','ok','preserved'),'not_retained_on_input')
        self.assertEqual(self.group('reject','reject'),'historical_miss')
        self.assertEqual(self.group('ok','unavailable'),'control_unknown')

    def test_uncertain(self):
        case=dict(status='assessed',observed=['ok','reject'])
        other=dict(status='assessed',observed=['ok','ok'])
        timeout=dict(status='timeout',observed=[])
        self.assertEqual(classify([case,case,other],2),['ok','unstable'])
        self.assertEqual(classify([case,case,timeout],2),['unavailable']*2)
        self.assertRaises(ValueError,classify,[case,case],2)
        self.assertRaises(ValueError,classify,[case,other,case],3)
        self.assertRaises(ValueError,classify,[timeout,timeout,dict(case,status='timeout')],2)

    def test_issued(self):
        x=dict(rule=None,issue=10,url='https://example.test/10')
        t=dict(issue=10,url=x['url'],accessed_utc='2026-12-28T15:00:00Z',references=[],basis='No sufficient evidence',
               cases=[dict(sql='select test',expect='parse')])
        validate_request(x,t)
        self.assertRaises(ValueError,validate_request,x,dict(t,issue=11))
        self.assertRaises(ValueError,validate_request,x,dict(t,cases=t['cases']*2))
        self.assertRaises(ValueError,validate_request,x,dict(t,accessed_utc='2026-12-28T15:00:00'))
        self.assertRaises(ValueError,validate_request,dict(x,rule='R1'),t)


class AdditionalReading(unittest.TestCase):
    def ok(self,repeat,stale=None):
        validate(dict(id='i',repeat=repeat,stale=stale,evidence='Test evidence steps 2, 4, 6'),{'p'},
                 {2:'note_read',3:'check',5:'note_read',6:'edit'},lambda _:set(range(1,5)))

    def test_delivered(self):
        x=dict(prior='p',before=2,seen=2,after=3)
        self.ok(x,x)
        self.ok(dict(x,seen=None))
        self.assertRaises(ValueError,self.ok,0,dict(x,seen=None))
        for change in (dict(prior='q'),dict(seen=5),dict(seen=3,after=6),dict(before=5),
                       dict(after=4),dict(after=2),dict(before=True)):
            self.assertRaises(ValueError,self.ok,dict(x,**change))

    def test_absence(self):
        self.ok(0,None)
        self.ok(None,0)
        self.assertRaises(ValueError,self.ok,False)


if __name__=='__main__':unittest.main()
