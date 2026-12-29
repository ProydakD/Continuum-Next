from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
from boundary_grid import (coordinates,contrasts,inspect_record,merge,rollup,
                           specifications,stage)
from facts import digest
from boundary_local import parse_stage,series


class Grid(unittest.TestCase):
    def test_sizes_and_reversal(self):
        for topic,n in ((74,128),(167,96)):
            cases=coordinates(topic)
            self.assertEqual(len(set(cases)),n)
            schedule=list(specifications({'earlier':topic}))
            self.assertEqual(len(schedule),n//8)
            self.assertEqual(cases,sum((r['keys']for r in schedule[::2]),[]))
            for a,b in zip(schedule[::2],schedule[1::2]):
                self.assertEqual(a['keys'],b['keys'][::-1])
                self.assertEqual(a['part'],b['part'])

    def test_matched_comparisons(self):
        rows={c:('ok' if c[1]=='0' else 'reject')for c in coordinates(74)}
        values=contrasts(74,rows)
        self.assertEqual([x['lost']for x in values],[0,64,0,0,0,0,0])
        rows['0000000']='unstable'
        self.assertTrue(all(x['unknown']==1 for x in contrasts(74,rows)))
        rows.pop('0000001')
        with self.assertRaises(ValueError):contrasts(74,rows)

    def test_multilevel(self):
        rows={c:('ok' if c[0]!='0' else 'reject')for c in coordinates(167)}
        factors=contrasts(167,rows)
        self.assertEqual([(x['levels'],x['gained'])for x in factors[:3]],[('01',32),('02',32),('12',0)])
        self.assertEqual([x['total']for x in factors[3:]],[48]*5)

    def test_unavailable(self):
        self.assertEqual(merge(['unavailable','ok']),'unavailable')
        self.assertEqual(merge(['reject','ok']),'unstable')
        with self.assertRaises(ValueError):merge(['ok'])
        self.assertEqual(rollup(24,[['import','other'],['init','other']])['observed'],['unstable','unknown'])

    def test_redact(self):
        wrapped=[{'status':'test','exit':0,'output':'unused\nMONITOR:["init","KeyError"]'}]
        self.assertEqual(parse_stage(wrapped),['init','KeyError'])
        self.assertFalse(stage(['init','Anything else']))
        self.assertFalse(stage(['unknown','KeyError']))
        self.assertEqual(parse_stage([{'status':'timeout'}]),['unavailable','unknown'])

    def test_binding_and_votes(self):
        job=dict(test='grid',script='b'*64,keys=['00','01'])
        trial=dict(status='assessed',observed=['ok','reject'])
        row=dict(job=digest(job),script=job['script'],report='c'*64,payload='d'*64,duration_ms=1,
                 start_ms=1,result=[trial,trial,dict(status='assessed',observed=['ok','ok'])])
        row['digest']=digest(row)
        self.assertEqual(inspect_record(job,row),['ok','unstable'])
        with self.assertRaises(ValueError):inspect_record(dict(job,keys=['01','00']),row)
        with self.assertRaises(ValueError):inspect_record(job,dict(row,start_ms=2))

    def test_generated_inputs(self):
        # Придуманные варианты, не закрытый материал.
        pattern='INSERT INTO {} ({},{}) VALUES ({},{}) ON CONFLICT ({}) DO UPDATE SET {}{}EXCLUDED.{}{}'
        a=pattern.format('tblx','a','b',41,42,'a','b','=','b','')
        b=pattern.format('tbly','c',' d',91,' 92','c','d',' = ','d',';')
        table=series(74,['',a],['',b])
        self.assertEqual(len(table),128)
        self.assertIn('41, 42',table['0000100'])
        with self.assertRaises(ValueError):series(74,['',a],['',a])
        a='CREATE TABLE blue (day TIMESTAMP NULL DEFAULT NOW() ON UPDATE NOW())'
        b='CREATE TABLE green (day TIMESTAMP NULL DEFAULT NOW ON UPDATE NOW)'
        c='CREATE TABLE red (logt DATETIME DEFAULT NOW() ON UPDATE NOW());'
        table=series(167,[a,b],[c])
        self.assertEqual(len(table),96)
        self.assertIn('DEFAULT NOW ON UPDATE NOW()',table['100010'])


if __name__=='__main__':unittest.main()
