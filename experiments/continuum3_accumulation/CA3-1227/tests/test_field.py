"""Независимые от среды тесты брокера, контроля карточек, планов и первого ответа."""
import copy
import unittest
from pathlib import Path
import tempfile
import sys
import types
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'field'))

import actions, plan, dispatch, study, transport, worker
from common import save, inventory, emit, sha, digest, data, EMPTY
from ledger import Ledger


class TestFiles(unittest.TestCase):
    def setUp(self):
        self.mem=types.SimpleNamespace(tools=[])
        self.vis={'lib/a.py':'one\ntwo\n','tests/b.py':'test\n','lib/c.py':'three\n'}
        self.public=[]
        self.files=actions.Copy(self.vis,['lib/a.py','lib/c.py'],self.mem,
                        lambda edits,extra: self.public.append((edits,extra)) or {'ok':False,'output':'fail'})

    def test_isolation(self):
        other=actions.Copy(self.vis,['lib/a.py'],self.mem,None)
        for key in ('../etc','tests/b.py','C:/abc','/lib/a.py','lib/../lib/a.py'):
            self.assertIn('error',self.files.edit_file([{'path':key,'old':'test','new':'X'}]))
        self.assertIn('error',self.files.read_file('../etc'))
        self.assertTrue(self.files.edit_file([dict(path='lib/a.py',old='one',new='uno')])['saved'])
        self.assertEqual(self.files.edits(),{'lib/a.py':'uno\ntwo\n'})
        self.assertEqual(other.read_file('lib/a.py')['content'],'one\ntwo\n')
        self.assertEqual('one\ntwo\n',self.vis['lib/a.py'])
        self.files.run_checks('assert True')
        self.assertEqual(self.public,[({'lib/a.py':b'uno\ntwo\n'},'assert True')])
        self.assertTrue(self.files.patch().startswith('--- a/lib/a.py\n+++ b/lib/a.py\n'))

    def test_atomic(self):
        edits=[dict(path='lib/a.py',old='one',new='uno'),dict(path='lib/c.py',old='missing',new='y')]
        self.assertIn('error',self.files.dispatch('edit_file',{'edits':edits}))
        self.assertFalse(self.files.edits())
        edits[1].update(old='three',new='1\n'*280)
        self.assertIn('error',self.files.edit_file(edits))
        self.assertFalse(self.files.edits())
        self.assertIn('error',self.files.dispatch('edit_file',{'edit':{}}))

    def test_search(self):
        self.assertEqual(self.files.browse('two')['hits'][0]['line'],2)
        self.assertEqual(len(self.files.browse(path='LIB/')['hits']),2)
        self.assertFalse(self.files.browse('three',skip=1)['hits'])
        self.assertEqual(self.files.read_file('lib/a.py',2,2)['content'],'two\n')
        self.assertFalse(self.files.read_file('tests/b.py')['editable'])
        self.assertIn('error',self.files.run_checks('b'*8200))

    def test_path_guard(self):
        for path in ('../etc','.git/log','prn.py','lib/COM1.py','.env','a/./b','C:/key','a//b','a\\b','/usr'):
            with self.subTest(path=path),self.assertRaises(ValueError):
                actions.validate_blobs({path:b'good'},[path])
        with self.assertRaises(ValueError):
            actions.validate_blobs({'abc':b'aa','ABC':b'ss'},['abc'])
        with self.assertRaises(ValueError):
            actions.validate_blobs({'abc':b'a\0b'},['abc'])

    def test_freshness(self):
        template='{{VISIBLE_TASK}}\n{{TOOLS_AND_WORKSPACE}}'
        text=actions.reader(template,'neutral',digest('s'),'box',self.mem,'technical')
        for s in ('D10','D0','arm','pilot','probe','ancestor','revised','hidden','secret','continuum_','git://'):
            self.assertNotIn(s,text)
        self.assertIn('neutral',text)
        self.assertIn('technical',text)


def example(k=200):
    cfg=dict(horizon=k,scope='diagnostic',project='p01',missing=['test'],probes=[t for t in plan.POINTS if t<=k])
    entries=[]
    metas=[]
    for step in range(1,k+1):
        for slot in range(9 if step in cfg['probes'] else 1):
            st=study.STRATA[(slot-1)%4 if slot else (step-1)%4]
            key=digest([step,slot])
            entries.append(dict(key=key,stratum=st,ancestors=[] if st=='novel' else [1],
                                proof=key,step=step,slot=slot))
            metas.append(dict(task=key,snapshot=digest(step+int(bool(slot))),judge=digest([key])))
    cases=plan.verify_cases(cfg,entries,metas)
    d=dict(stage='dev',projects=['p01'],baseline=plan.BASELINE,checkpoints=list(plan.POINTS),seed=plan.SEED,
           probe_slots=8,model=study.MODEL,effort='xhigh',cost_basis='shadow',protocol_sha256=digest('test'),
           observed_points=cfg['probes'],cases_sha256=sha(emit(cases)))
    return cfg,entries,metas,cases,d


class TestFieldPlan(unittest.TestCase):
    def test_schedule(self):
        _,_,_,cases,d=example()
        planned=plan.schedule(d,cases)
        self.assertEqual(len(planned),1080)
        self.assertEqual(planned,study.schedule(d,cases))
        lookup={(r['arm'],r['step'],r['slot']):r for r in planned}
        for k in plan.POINTS:
            source='D' if k==10 else 'D10'
            if k>10:
                self.assertIsNone(lookup['D10',k-9,0]['parent'])
            for slot in range(1,9):
                self.assertIsNone(lookup['D0',k,slot]['parent'])
                self.assertEqual(lookup['D10',k,slot]['parent'],lookup[source,k,0]['id'])
                self.assertEqual(lookup['D',k,slot]['parent'],lookup['D',k,0]['id'])
        planned[1]['task']=digest('wrong')
        with self.assertRaises(ValueError):
            Ledger(None,planned)

    def test_partial(self):
        _,_,_,cases,d=example(25)
        planned=plan.schedule(d,cases)
        self.assertEqual(len(planned),206)
        with tempfile.TemporaryDirectory() as tmp:
            with Ledger(Path(tmp)/'test.sqlite',planned) as l:
                self.assertEqual(l.results(),[])
        with self.assertRaises(ValueError):
            study.schedule(d,cases)

    def test_prevent_drift(self):
        cfg,entries,metas,cases,d=example()
        i=next(i for i,e in enumerate(entries) if e['step']==25 and e['slot']==1)
        entries_bad=copy.deepcopy(entries)
        entries_bad[i]['ancestors']=[24]
        with self.assertRaises(ValueError):plan.verify_cases(cfg,entries_bad,metas)
        entries_bad[i].update(ancestors=[],stratum='novel')
        with self.assertRaises(ValueError):plan.verify_cases(cfg,entries_bad,metas)
        metas[i]['snapshot']=metas[i-1]['snapshot']
        with self.assertRaises(ValueError):plan.verify_cases(cfg,entries,metas)
        cases[i]['task']=digest('other')
        with self.assertRaises(ValueError):plan.schedule(d,cases)

    def test_recover(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            row={'id':digest('a'),'role':'probe','parent':None,'arm':'A'}
            packet=worker.receipt_dir(root,row['id'])
            packet.mkdir(parents=True)
            self.assertIsNone(worker.recover(root,row))
            for key in ('logical','physical'):
                (packet/(key+'.manifest')).write_bytes(EMPTY)
            (packet/'patch.diff').write_bytes(b'diff')
            response=dict(assignment=row['id'],artifacts=inventory(packet),physical_parent_confirmed=sha(EMPTY))
            save(packet/'response.json',response)
            self.assertEqual(worker.recover(root,row),(response,EMPTY,EMPTY))
            (packet/'patch.diff').write_bytes(b'tamper')
            with self.assertRaises(ValueError): worker.recover(root,row)

    def test_isolation_confirmation(self):
        for key in ('instructionSources','turns','forkedFromId','parentThreadId','environments','cwd','attachedToThreadId'):
            with self.subTest(key=key):
                dummy=types.SimpleNamespace(home=Path.cwd(),prime=False,model_ready=lambda:True,
                        available=lambda:dict(ordinary=True,reached=False,has_margin=True))
                thread=dict(id='test',turns=[],forkedFromId=None,parentThreadId=None,environments=[],
                            attachedToThreadId=None,cwd=str(Path.cwd()),ephemeral=True,cliVersion='test')
                response=dict(instructionSources=[],thread=thread,cwd=str(Path.cwd()),isolatedDynamicTools=True,
                              model=study.MODEL,modelProvider='openai',reasoningEffort='xhigh')
                del (thread if key in thread else response)[key]
                dummy.req=lambda *a:response
                with self.assertRaises((KeyError,transport.Closed)):
                    transport.App.new(dummy,actions.TOOLS,**transport.CONFIG)

    def test_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'checkout').mkdir()
            row=dict(step=1,slot=0,task='t',snapshot='s',judge='j')
            report=dict(task='hello',hints='module',allowed=['lib/file.py'])
            def run(blobs):
                meta=dict(visible={n:sha(b) for n,b in blobs.items()},**row)
                with patch.object(dispatch,'read_card',return_value=(meta,blobs,report,{})):
                    dispatch.prepare(root,'historical',[row])
                    self.assertEqual(inventory(root/'checkout'),meta['visible'])
            run({'lib/file.py':b'code','other.py':b'old'})
            inode=(root/'checkout').stat().st_ino
            run({'lib/file.py':b'update'})
            self.assertEqual(inode,(root/'checkout').stat().st_ino)
            (root/'checkout'/'foreign').write_text('external')
            with self.assertRaises(ValueError): run({'lib/file.py':b'update'})


if __name__=='__main__': unittest.main()
