from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
from dialect_scope import merge,normalize,assess
from dialect_local import parse_output,roster
from facts import digest


class Dialects(unittest.TestCase):
    def test_choice(self):
        content=b"_dialect_lookup = {\n    'b': ('f','y'),\n    'a': ('e','x'),\n}\n"
        self.assertEqual(roster(content),['a','b'])
        with self.assertRaises(ValueError):roster(content.replace(b"'b'",b"'a'"))
        with self.assertRaises(ValueError):roster(b"changed")

    def test_dedicated_failure(self):
        data=[dict(status='test',exit=0,output='log\nOBSERVED:[true,["ok","init_drop"]]')]
        self.assertEqual(parse_output(data)['results'],['ok','init_drop'])
        self.assertEqual(parse_output([dict(status='timeout')])['status'],'timeout')
        data[0]['output']+='\nOBSERVED:[true,[]]'
        self.assertEqual(parse_output(data)['status'],'unavailable')

    def test_order_and_binding(self):
        job=dict(reverse=True,script='a'*64)
        row=dict(job=digest(job),script='a'*64,payload='b'*64,response='c'*64,
                 status='measured',results=['parse','init'],matches=True,duration_ms=0,start_ms=1)
        row['digest']=digest(row)
        keys=['alpha','beta']
        self.assertEqual(normalize(row,job,keys),dict(alpha='init',beta='parse'))
        with self.assertRaises(ValueError):normalize(row,dict(job,reverse=False),keys)
        with self.assertRaises(ValueError):normalize(dict(row,start_ms=2),job,keys)
        with self.assertRaises(ValueError):normalize(row,job,keys+['gamma'])

    def test_unknown_not_failure(self):
        self.assertEqual(merge('ok','unavailable'),'unavailable')
        self.assertEqual(merge('ok','init'),'unstable')
        control=dict(a='ok',b='ok',c='parse',d='ok')
        ref=dict(a='ok',b='ok',c='ok',d='unstable')
        result=assess(list(control),control,ref,dict(a='ok',b='unstable',c='init_drop',d='parse'))
        self.assertEqual(result['eligible'],2)
        self.assertEqual(result['state'],'unknown')
        self.assertEqual(result['changed'],{})
        diff=assess(list(control),control,ref,dict(a='missing',b='unstable',c='init_drop',d='parse'))
        self.assertEqual(diff['changed'],{'a':'missing'})
        self.assertEqual(diff['state'],'different')
        self.assertEqual(diff['unknown'],{'b':'unstable'})


if __name__=='__main__':unittest.main()
