"""Порции не должны менять ни один голос. Тестовые копии только во временном каталоге."""
import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
from facts import CHAIN,RISK,data,digest,emit,filehash,rows,uniq
import judges
import panels


class Partition(unittest.TestCase):
    def test_boundaries(self):
        for size in (0,1,199,200,201,413,979,1080):
            ids={f'{i:020x}':i for i in range(size)}
            parts=panels.partition(ids)
            self.assertEqual(len(parts),(size+199)//200)
            self.assertEqual(sorted(ids),sum(parts,[]))
            if size:self.assertLessEqual(max(map(len,parts))-min(map(len,parts)),1)

    def test_identical_assignments(self):
        all_={f'{i:020x}':i for i in range(1080)}
        result=panels.sliced(all_,all_,'ab')
        self.assertEqual(len(result),12)
        for k in range(1,7):self.assertEqual(result['hist_a'+str(k)],result['hist_b'+str(k)])

    def test_no_outside_target(self):
        with self.assertRaises(ValueError):panels.sliced({'m':0},{'n':1},'c')

    def test_path_guard(self):
        for role in ('hist_a7','hist_b0','hist_b','../x','x','hist_11'):
            with self.assertRaises(ValueError):panels.selection(ROOT,role)


def write(p,obj):judges.write(p,data(obj)+b'\n')


class Reconstruction(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.suite=panels.SUITE
        self.aliases={f'{i:020x}':dict(id=f'{i:020x}',scope='work') for i in range(201)}
        self.out=self.root/'export/review'/self.suite
        self.mask=self.root/'private/masked'/self.suite
        judges.write(self.mask/'index.jsonl',emit(self.aliases.values()))
        judges.write(self.out/'index.jsonl',emit(self.aliases.values()))
        write(self.root/'journal/mask-histpanel.json',dict(aliases=201))
        self.conflict=[{'id':k,'fields':['rejected']} for k in list(self.aliases)[:2]]
        dispute=self.root/'private/disputes'/self.suite/'ids.jsonl'
        judges.write(dispute,emit(self.conflict))
        judges.write(self.out/'disputes.jsonl',emit(self.conflict))
        write(self.root/'journal/disputes-histpanel.json',dict(show=filehash(dispute)))
        write(self.out/'source.json',dict(roles=['hist_panel_a','hist_panel_b'],third='hist_panel_c'))

    def test_lossless(self):
        done=[]
        with patch.object(judges,'cases',return_value=self.aliases):
            for layer,sides in [('initial','ab'),('third','c')]:
                panels.prepare(self.root,layer)
                for role,segment in panels.material(self.root,self.aliases,layer).items():
                    p=self.root/'roles'/role
                    jobs=[]
                    for row in segment:
                        item=dict(id=row['id'],prior_ids=[],evidence='test only',
                           chain={k:None for k in CHAIN},**{k:None for k in RISK})
                        item['rejected']=int(role.startswith('hist_b') and row['id'] in list(self.aliases)[:2])
                        jobs.append(item)
                    judges.write(p/'verdicts.jsonl',emit(reversed(jobs)))
                    judges.write(p/'README.md',b'Test\n')
                    done.append(dict(op='finish',role=role,value='roles/'+role+'/README.md'))
                    panels.validate(self.root,role)
                for side in sides:panels.combine(self.root,side)
        judges.write(self.root/'journal/role-events.jsonl',emit(done))
        self.assertEqual(len(panels.verify(self.root,self.suite)),5)
        self.assertTrue(panels.local(self.root,self.root))
        p=self.root/'roles/hist_a1/verdicts.jsonl'
        first=rows(p)
        first[3]['rejected']=1
        p.write_bytes(emit(first))
        with self.assertRaises(ValueError):panels.verify(self.root,self.suite)


if __name__=='__main__':unittest.main()
