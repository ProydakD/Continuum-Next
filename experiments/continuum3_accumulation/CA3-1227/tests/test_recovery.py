"""Инцидент с двумя одинаковыми уведомлениями. Близкие неэквивалентные случаи остаются ошибками."""
import copy
import importlib.util
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
import facts
import recovery


class CounterRecovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proof,cls.event,cls.raw=recovery.control(ROOT)

    def test_control_original_and_current(self):
        spec=importlib.util.spec_from_file_location('original_counter',ROOT/'evidence/facts-at-gate.py')
        historical=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(historical)
        with self.assertRaisesRegex(ValueError,'counter drift'):historical.receipts(self.proof)
        case=copy.deepcopy(self.proof)
        calc,valid=facts.receipts(case)
        self.assertTrue(valid)
        self.assertEqual(calc['input']+calc['output'],453834)
        self.assertEqual(calc['shadow'],5565272)
        self.assertEqual(self.proof,case)

    def test_duplicate_at_other_id_stops(self):
        with self.assertRaisesRegex(ValueError,'counter drift'):
            facts.receipts(self.proof|dict(id='b'*64))

    def test_reordered_or_modified_notification_not_accepted(self):
        for field in ('last','total'):
            changed=copy.deepcopy(self.proof)
            duplicate=next(a for a in changed['usage'] if a['seq']==84)
            duplicate[field]['inputTokens']+=1
            with self.assertRaises(ValueError):facts.receipts(changed)
        changed=self.proof|dict(usage=self.proof['usage'][::-1])
        with self.assertRaises(ValueError):facts.receipts(changed)

    def test_remove_actual_receipt_forbidden(self):
        changed=copy.deepcopy(self.proof)
        changed['usage']=facts.receipt_increments(self.proof)
        changed['metering']['engine_receipts']=30
        with self.assertRaises(ValueError):facts.receipts(changed)

    def test_wrong_artifact_or_counter_rejected(self):
        with self.assertRaises(ValueError):
            facts.receipts(self.proof|dict(artifacts={'trace.jsonl':'d'*64}))
        wrong=copy.deepcopy(self.proof)
        wrong['metering']['output_tokens']+=1
        with self.assertRaises(ValueError):facts.receipts(wrong)

    def test_development_still_identical(self):
        if not (ROOT/'export/cal1/primary.jsonl').is_file():self.skipTest('no calibration archive')
        for record in facts.rows(ROOT/'export/cal1/primary.jsonl'):
            self.assertIs(facts.receipt_increments(record),record['usage'])
            self.assertTrue(facts.receipts(record)[1])


if __name__=='__main__':unittest.main()
