"""Границы расширения календарного резерва. При первой остановке исходы не нужны."""
from pathlib import Path
import tempfile
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
from facts import data,rows,emit,sha
from stats import assess
import administrative as a


class Calendar(unittest.TestCase):
    def setUp(self):
        self.free=11*1024**3

    def test_strict_boundaries(self):
        for second,expected in [(a.FIRST-426,False),(a.FIRST-425,True),
                                (a.SECOND-426,True),(a.SECOND-425,False)]:
            self.assertEqual(a.possible(second,222,True,self.free),expected)
        for wave,expected in [(221,False),(222,True),(239,True),(240,False)]:
            self.assertEqual(a.possible(a.FIRST,wave,True,self.free),expected)

    def test_quota_and_disk_reserve(self):
        self.assertFalse(a.possible(a.FIRST,238,False,self.free))
        self.assertFalse(a.possible(a.FIRST,238,True,10*1024**3))

    def test_prefix_and_prohibited_duplicate(self):
        if not (ROOT/'export/dev1/primary.jsonl').is_file():self.skipTest('no development series')
        _,dev=assess(ROOT,'dev1',{},set())
        first=[x for x in dev if x['wave']<=18]
        self.assertEqual(len(first),88)
        sealed=rows(ROOT/'export/dev1/sealed.jsonl')
        with tempfile.TemporaryDirectory() as work:
            root=Path(work).resolve()
            for name in ('journal','export/hist02','reg/hist02'):
                (root/name).mkdir(parents=True)
            plan=(ROOT/'reg/dev1/plan.jsonl').read_bytes()
            (root/'reg/hist02/plan.jsonl').write_bytes(plan)
            mark=dict(events=123,head='barrier')
            (root/'journal/hist02-018.json').write_bytes(data(mark))
            rec=dict(run='hist02',wave=18,sealed=88,files={'sealed.jsonl':sha(emit(sealed[:88]))},anchor=mark,
                     plan_sha256=sha(plan),first_stop=a.FIRST,second_stop=a.SECOND,at_unix=a.FIRST,
                     resource_ready=False,free_bytes=self.free,allowed=False,issues_by_check=0)
            (root/'journal/schedule-cut.json').write_bytes(data(rec))
            log=root/'export/hist02/sealed.jsonl'
            log.write_bytes(emit(sealed[:88]))
            report=a.measure(root,first)
            self.assertEqual(report['extra'],0)
            self.assertEqual(report['initial'],report['observed'])
            self.assertIsNone(report['initial']['effects']['H'][200])
            log.write_bytes(emit(sealed[:88][::-1]))
            with self.assertRaisesRegex(ValueError,'sample changed'):
                a.measure(root,first)
            log.write_bytes(emit(sealed))
            with self.assertRaisesRegex(ValueError,'unexpected extension'):a.measure(root,dev)


if __name__=='__main__':unittest.main()
