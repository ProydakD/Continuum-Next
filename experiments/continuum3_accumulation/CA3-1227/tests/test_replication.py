"""Подмены статуса и старых материалов должны блокировать вывод о репликации."""
from pathlib import Path
import tempfile
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
import replication as replay
from facts import data, emit, sha


class Packaging(unittest.TestCase):
    def test_change_boundary(self):
        old={'REPORT.md':'old', 'export/hist05/primary.jsonl':'stable'}
        updated=dict(old, **{'REPORT.md':'new','interpretation/replication.md':'extra'})
        self.assertEqual(replay.compare(old,updated),dict(identical=1,added=1,changed=1))
        for bad in [{}, dict(updated, unauthorized='new'),
                    dict(updated, **{'export/hist05/primary.jsonl':'changed'})]:
            with self.assertRaises(ValueError):
                replay.compare(old,bad)

    def test_append_only(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'journal').mkdir()
            (root/'measurements').mkdir()
            before={}
            for name, n in [('agents.jsonl',1),('journal/role-events.jsonl',3)]:
                raw=emit([{'role':'initial'}])
                before[name]=sha(raw)
                (root/name).write_bytes(raw+emit([{'role':'replication'}]*n))
            before['recipe.json']=sha(data({'kind':'candidate'})+b'\n')
            (root/'recipe.json').write_bytes(data({'kind':'delivery'}))
            original={'agents':{},'next_decision':{},'overall':'inconclusive'}
            before['DECISIONS.json']=sha(data(original)+b'\n')
            extra={'additional_issued':0}
            original['agents']['replication']=1
            original['next_decision']['sensitivity_screen']=extra
            (root/'measurements/next-sensitivity.json').write_bytes(data(extra))
            (root/'DECISIONS.json').write_bytes(data(original))
            replay.unappend(root,before)
            original['overall']='different'
            (root/'DECISIONS.json').write_bytes(data(original))
            with self.assertRaises(ValueError):
                replay.unappend(root,before)


class RepeatEvidence(unittest.TestCase):
    def setUp(self):
        self.plan=dict(id='v1',role='main',arm='D',step=11,slot=0,judge='j')
        self.original=dict(id='v1',run='hist02',response_sha256='r',artifacts={'patch.diff':'p'},
                           receipt='abc',judgment={'status':'judged','success':1,'passed':2})
        self.sealed=dict(id='v1',judge='j',receipt='abc',status='judged',success=1)
        verdict=dict(self.original['judgment'])
        self.new=dict(id='v1',arm='D',step=11,slot=0,judge='j',run='hist02',first='r',patch='p',
                      duration_ms=50,execution='isolated_replay',sealed=verdict,replayed=verdict,match=True)

    def verify(self, **args):
        return replay.evidence_pair(('v1','D',1),self.plan,self.original,self.sealed,dict(self.new,**args))

    def test_replay(self):
        self.assertTrue(self.verify())
        other=dict(self.new['sealed'],success=0)
        self.assertFalse(self.verify(replayed=other,match=False))
        with self.assertRaises(ValueError):
            self.verify(replayed=other)

    def test_substitution(self):
        for key in ('id','arm','run','step','slot','judge','first','patch','sealed','execution'):
            with self.subTest(key=key),self.assertRaises(ValueError):
                self.verify(**{key:'foreign'})


if __name__=='__main__':
    unittest.main()
