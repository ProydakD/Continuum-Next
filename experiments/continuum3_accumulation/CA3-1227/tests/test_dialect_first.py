from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
from dialect_first import compare, program, value
from facts import digest


class Single(unittest.TestCase):
    def test_isolation(self):
        blob = program('alpha', ['alpha','beta'])
        compile(blob, '<capsule>', 'exec')
        self.assertIn(b"dialects=['alpha']\n",blob)
        self.assertIn(b"['alpha', 'beta']==sorted(_dialect_lookup)",blob)
        self.assertIn(b"return 'init_order'",blob)
        with self.assertRaises(ValueError):
            program('alpha', ['beta'])

    def test_narrower_reason(self):
        self.assertEqual(compare('init_order','init_order','init','ok','ok'), ('init_order','same'))
        self.assertEqual(compare('init_order','init_order','init_repeat','ok','ok')[1], 'different')
        self.assertEqual(compare('init_drop','init_drop','init_drop','ok','ok')[1], 'same')
        self.assertEqual(compare('init','init_drop','init','ok','ok')[1], 'unknown')
        self.assertEqual(compare('ok','ok','ok','ok','parse')[1], 'unknown')

    def test_binding(self):
        job = dict(repeat=1, dialect='alpha')
        x = dict(job=job,payload='a'*64,response='b'*64,status='measured',results=['ok'],
                 matches=True,duration_ms=0,start_ms=1)
        def seal(row):
            return dict(row,digest=digest(row))
        self.assertEqual(value(seal(x),job),'ok')
        self.assertEqual(value(seal(dict(x,matches=False)),job),'unavailable')
        with self.assertRaises(ValueError):
            value(seal(x),dict(job,repeat=2))
        with self.assertRaises(ValueError):
            value(seal(dict(x,results=['ok','ok'])),job)
        with self.assertRaises(ValueError):
            value(dict(seal(x),results=['init']),job)


if __name__ == '__main__':unittest.main()
