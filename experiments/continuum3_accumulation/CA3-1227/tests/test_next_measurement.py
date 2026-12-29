import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
from next_measurement import projection


def units():
    for k in range(1,26):
        for a in ('A','B','C','D'):
            yield 'main', k, 0, a
        if k >= 16:
            yield 'rebuild', k, 0, 'D10'
        if k in (10,25):
            for slot in range(1,9):
                for a in ('A','B','C','D','D10','D0'):
                    yield 'probe', k, slot, a


def records():
    return [dict(run='dev1', role=role, step=k, slot=slot, arm=a, completed_meter=True,
                 paired_meter=True, elapsed=100, id=str(n),
                 recorded=dict(input=7, cached=6, output=3, reasoning=1, shadow=2))
            for n,(role,k,slot,a) in enumerate(units())]


class SensitivityBudget(unittest.TestCase):
    def test_exact(self):
        val = projection(records())
        self.assertIsNone(val['actual_usd'])
        self.assertEqual(val['additional_issued'], 0)
        self.assertEqual(val['all_if_gate_passes'], dict(sessions=182, tokens=1820,
                         elapsed_sum_ms=18200, shadow_deci_microusd=364))
        self.assertEqual([x['sessions'] for x in val['per_phase'].values()], [16,100,10,48,8])

    def test_proxy_weights(self):
        for level, arm, weight in [(10,'D',0),(25,'D',2),(25,'A',2),(25,'D0',2),
                                    (25,'D10',1),(25,'C',1),(25,'B',1)]:
            data = records()
            row, = [x for x in data if x['step']==level and x['slot']==3 and x['arm']==arm]
            row['recorded']['shadow'] += 100
            self.assertEqual(projection(data)['all_if_gate_passes']['shadow_deci_microusd'], 364+100*weight)

    def test_deny_bad_coverage_or_missing_costs(self):
        r = records()
        for bad in [r[1:], r+[r[0]], r[:-1]+[dict(r[-1],id=r[0]['id'])],
                    r[:-1]+[dict(r[-1],completed_meter=False)],
                    r[:-1]+[dict(r[-1],recorded=dict(shadow=None))]]:
            with self.assertRaises(ValueError):
                projection(bad)

    def test_not_using_outcomes_or_history(self):
        rows = records()
        self.assertEqual(projection(rows),projection([dict(r,accepted=0) for r in rows] + [dict(run='hist05')]))


if __name__=='__main__':
    unittest.main()
