"""Контрольный блок S200: в этих тестах нет исполнителей и нет исходов опыта."""
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'analysis'),str(ROOT/'fresh')]
import freshset as f
import f_core
import f_ledger as ledger
from facts import digest,sha


def cards():
    snap,parents=f.terminal(ROOT)
    return [dict(project='p02',step=200,slot=i+1,stratum=kind,task=digest(i),judge=digest(['test',i]),
                 snapshot=snap) for i,kind in enumerate(f.KIND)],parents


def inputs(p):
    return dict(**{k:p[k] for k in ledger.INPUTS},session=p['id'][:20],started_ms=p['wave']*100+p['position'])


def before(parent):
    if not parent:return (ledger.EMPTY_BYTES,)*2
    return tuple((parent+c).encode() for c in ('l','p'))


class S200(unittest.TestCase):
    def setUp(self):
        cases,parents=cards()
        self.plan=f.schedule(cases,parents,digest('test'))
        self.external={p:dict(state='sealed',after=sha(before(p)[0]),physical_after=sha(before(p)[1]))
                       for p in parents.values() if p}
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db=Path(tmp.name)/'synthetic.sqlite'
        fixture=patch.object(f_core,'external',return_value=self.external)
        fixture.start()
        self.addCleanup(fixture.stop)

    def test_schedule(self):
        self.assertEqual(len(f.check_plan(self.plan)['p02']),56)
        for k in range(8):
            group=self.plan[7*k:7*k+7]
            source={p['arm']:p['parent'] for p in group}
            self.assertEqual(source['D'],source['U'])
            self.assertNotEqual(source['U'],source['D10'])
            self.assertIsNone(source['D0'])

    def test_mutated(self):
        for key,bad in [('parent',digest('alien')),('id',digest('replacement')),('snapshot',digest('tree'))]:
            p=[v.copy() for v in self.plan]
            p[0][key]=bad
            self.assertRaises(ValueError,f.check_plan,p)
        self.assertRaises(ValueError,f.check_plan,self.plan[:-1])

    def test_distinct_arms(self):
        p=[v.copy() for v in self.plan]
        p[0]=p[1]
        self.assertRaises(ValueError,f.check_plan,p)

    def test_parents_required(self):
        with ledger.Ledger(self.db,self.plan) as log:
            for p in self.plan[:7]:
                rid=p['id']
                a,b=before(p['parent'])
                with self.assertRaises(ValueError):log.issue(rid,inputs(p),a,b+b'drift')
                log.issue(rid,inputs(p),a,b)
                with self.assertRaises(ValueError):log.save(rid,{'fake':True},a,b+b'write')
            other=self.plan[7]
            with self.assertRaises(ValueError):log.issue(other['id'],inputs(other),*before(other['parent']))

    def test_restart_each_wave(self):
        head=None
        for k in range(8):
            with ledger.Ledger(self.db,self.plan,anchor=head,resume=head is not None) as log:
                for p in self.plan[7*k:7*k+7]:
                    rid=p['id']
                    prior=before(p['parent'])
                    log.issue(rid,inputs(p),*prior)
                    log.save(rid,{'assignment':rid,'synthetic':True},*prior)
                    log.judge(rid,dict(status='judged',success=0,critical=0))
                    log.seal(rid,dict(ended_ms=(k+1)*100+50,missing_reason='synthetic'))
                head=log.anchor()
        with ledger.Ledger(self.db,self.plan,anchor=head,resume=True) as log:
            self.assertEqual(len(log.results()),56)
            self.assertEqual(head['events'],56*5)
            self.assertEqual(log.pending(),[])

    def test_cannot_execute_source(self):
        self.assertRaises(ValueError,f_core.reopen,'hist02')
        self.assertRaises(ValueError,f_core.reopen,'fresh02')


class Noise(unittest.TestCase):
    @staticmethod
    def pairs(d,u,disagree):
        return {k:dict(n=8,paired_pp=n,win=disagree,loss=0) for k,n in [
            ('D-U',d-u),('D-D0',d),('U-D0',u),('D-D10',d),('U-D10',u)]}

    def test_signed_balance_can_cancel(self):
        p=self.pairs(25,25,1)
        p['D-U']['loss']=1
        x=f.interpret(p,(0,25,25))
        self.assertTrue(x['sign_reproduced'])
        self.assertEqual(x['same_state_disagreement_pp'],25)
        self.assertFalse(x['above_disagreement'])

    def test_early_variation_not_less(self):
        self.assertFalse(f.interpret(self.pairs(25,12.5,1),(-12.5,25,25))['sign_reproduced'])

    def test_neither_pair_independently_proves_prior_hypothesis(self):
        self.assertFalse(f.interpret(self.pairs(25,25,0),(0,0,25))['sign_reproduced'])
        self.assertTrue(f.interpret(self.pairs(25,25,0),(0,25,25))['above_disagreement'])

    def test_no_primary_estimate(self):
        self.assertIsNone(f.interpret(self.pairs(25,25,0),(0,None,25)))

    def test_missing(self):
        p=self.pairs(25,25,0)
        p['D-U']['n']=7
        self.assertIsNone(f.interpret(p,(0,25,25)))


if __name__=='__main__':unittest.main()
