"""Повтор той же технической аномалии. Любая замена или вторая выдача недопустима."""
import copy
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
import facts
import recovery


class CounterAfterPause(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proof,cls.event,cls.raw=recovery.control_165(ROOT)

    def test_only_second_version_allows_second_case(self):
        spec=importlib.util.spec_from_file_location('earlier',ROOT/'evidence/facts-at104.py')
        old=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(old)
        with self.assertRaisesRegex(ValueError,'counter drift'):old.receipts(self.proof)
        case=copy.deepcopy(self.proof)
        raw,known=facts.receipts(case)
        self.assertTrue(known)
        self.assertEqual(raw['shadow'],8518744)
        self.assertEqual(raw['input']+raw['output'],462598)
        self.assertEqual(case,self.proof)
        original=recovery.control(ROOT)[0]
        self.assertEqual(old.receipts(original),facts.receipts(original))

    def test_provenance(self):
        for change in (dict(id='f'*64),dict(run='hist05'),dict(artifacts={'trace.jsonl':'c'*64}),
                       dict(id=recovery.control(ROOT)[0]['id'])):
            with self.assertRaises(ValueError):facts.receipts(self.proof|change)

    def test_preserve_strict_order_and_counts(self):
        for field in ('last','total'):
            case=copy.deepcopy(self.proof)
            duplicate=next(a for a in case['usage'] if a['seq']==51)
            duplicate[field]['cachedInputTokens']+=1
            with self.assertRaises(ValueError):facts.receipts(case)
        case=copy.deepcopy(self.proof)
        case['usage']=facts.receipt_increments(case)
        case['metering']['engine_receipts']=31
        with self.assertRaises(ValueError):facts.receipts(case)

    def test_unrelated_data_is_not_rewritten(self):
        for case in facts.rows(ROOT/'export/dev1/primary.jsonl'):
            self.assertIs(facts.receipt_increments(case),case['usage'])


if __name__=='__main__':unittest.main()
