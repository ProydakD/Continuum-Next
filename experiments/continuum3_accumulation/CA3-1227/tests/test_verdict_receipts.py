from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
from verdict_receipts import qualified,bind,digest,CONTROL


class Receipts(unittest.TestCase):
    def setUp(self):
        self.v=dict(status='judged',passed=1,success=1,critical=0,reason='pass',assessed_ms=101,elapsed_ms=203,
                    evidence=dict(attempts=3,checks=5,stable=True,receipt=CONTROL))
        self.task=dict(slot=4,judge='1'*64)
        self.r=dict(id='a'*64,run='fresh02',response_sha256='2'*64,
                    judgment=dict(status='judged',success=1,critical=0,passed=1,reason_sha=digest('pass'),
                                  judgment_sha256=digest(self.v)))
        self.item=dict(assignment=self.r['id'],first=self.r['response_sha256'],judge=self.task['judge'],verdict=self.v)

    def test_hash_not_identity(self):
        bind(self.r,self.task,self.item)
        for k in ('assignment','first','judge'):
            self.assertRaises(ValueError,bind,self.r,self.task,{**self.item,k:'3'*64})
        self.assertRaises(ValueError,bind,self.r,self.task,dict(self.item,verdict=dict(self.v,elapsed_ms=202)))

    def test_field_exposure(self):
        for evidence in (dict(self.v['evidence'],payload='other'),dict(self.v['evidence'],receipt='f'*64)):
            self.assertRaises(ValueError,qualified,'fresh02',self.task,dict(self.v,evidence=evidence))

    def test_sql(self):
        v=dict(self.v,evidence=dict(attempts=3,checks=2,passed=[2,2,2],stable=True))
        qualified('hist02',dict(slot=0),v)
        v['evidence']['passed'][1]=1
        self.assertRaises(ValueError,qualified,'hist02',dict(slot=0),v)
        v['evidence']=dict(attempts=3,checks=7,results=['ok']*3,stable=True)
        qualified('hist02',self.task,v)
        v['evidence']['results'][1]='other'
        self.assertRaises(ValueError,qualified,'hist02',self.task,v)

    def test_js(self):
        v=dict(self.v,reason='accepted',evidence=dict(runs=22,complete=True,failures=0,vectors=4,contract_passed=4,
                                                     check_sha256='d'*64))
        qualified('hist05',dict(slot=0),v)
        self.assertRaises(ValueError,qualified,'hist05',dict(slot=0),dict(v,reason='behavior'))
        v=dict(self.v,evidence=dict(failed=[],observed=[2,[[3,5]]],cases=2,digest='2'*64,judge='1'*64))
        qualified('hist05',self.task,v)
        v['evidence']['observed'][1]=[[1,'irrelevant']]
        self.assertRaises(ValueError,qualified,'hist05',self.task,v)

    def test_timeout(self):
        v=dict(status='timeout',critical=0,success=0,reason='wall')
        for run in ('fresh02','hist02','hist05'):qualified(run,self.task,v)
        self.assertRaises(ValueError,qualified,'hist05',self.task,dict(v,passed=0))


if __name__=='__main__':unittest.main()
