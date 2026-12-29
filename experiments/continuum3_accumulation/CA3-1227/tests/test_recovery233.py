from pathlib import Path
import copy
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
import facts
import receipt233 as correction


class Counter233(unittest.TestCase):
    def setUp(self):
        self.x=facts.load(ROOT/'evidence/counter233.json')

    def test_strict_outside(self):
        with self.assertRaisesRegex(ValueError,'counter drift:'):
            facts.receipts(self.x)
        with correction.accounting(ROOT):
            original=facts.digest(self.x)
            self.assertEqual(len(facts.receipt_increments(self.x)),12)
            actual,complete=facts.receipts(self.x)
            self.assertFalse(complete)
            self.assertEqual((actual['input'],actual['cached'],actual['output']),(76247,65434,2786))
            self.assertEqual(facts.digest(self.x),original)
            self.assertEqual(self.x['metering']['engine_receipts'],13)
            self.assertIsNone(self.x['metering']['shadow_deci_microusd'])
        with self.assertRaisesRegex(ValueError,'counter drift:'):
            facts.receipts(self.x)

    def test_restore_even_on_error(self):
        old=facts.receipt_increments
        with self.assertRaises(ValueError):
            with correction.accounting(ROOT):
                with correction.accounting(ROOT):
                    self.fail('unexpected nested projection')
        self.assertIs(facts.receipt_increments,old)

    def test_not_another_session(self):
        for r in (dict(self.x,run='hist02'),dict(self.x,id='a'*64),
                  dict(self.x,artifacts={'trace.jsonl':'b'*64})):
            with correction.accounting(ROOT),self.assertRaises(ValueError):
                facts.receipts(r)

    def test_no_promoting_lower_bound(self):
        for part in ('completion','metering','usage'):
            x=copy.deepcopy(self.x)
            if part=='completion':
                x[part]['usage']=x[part]['usage_lower_bound']
            if part=='metering':
                x[part]['input_tokens']=76247
            if part=='usage':
                x[part][-1]['last']['inputTokens']+=1
            with correction.accounting(ROOT),self.assertRaises(ValueError):
                facts.receipts(x)

    def test_explicit_cumulative(self):
        before,proof,raw=correction.control(ROOT)
        total=sum(b['last']['totalTokens'] for b in proof['usage'])
        self.assertEqual(total,90546)
        self.assertEqual(total-before['bill']['last']['totalTokens'],79033)
        self.assertEqual(raw['input']+raw['output'],79033)

    def test_both_previous_still_bound(self):
        for i in [104,165]:
            prior=facts.load(ROOT/f'evidence/counter{i}.json')
            base=facts.receipts(prior)
            with correction.accounting(ROOT):
                self.assertEqual(facts.receipts(prior),base)


if __name__=='__main__':unittest.main()
