"""Положительные и отрицательные контроли расчётов. Не данные исполнителей."""
import copy
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
import facts,stats


def row(t,arm,ok,slot=0,stale=0,critical=0,status='judged',age=None):
    value=dict(id=f'TEST-{t}-{slot}-{arm}',step=t,arm=arm,slot=slot,stratum='novel' if not age else 'reuse',
               role='probe' if slot else 'main',automatic=int(ok),status=status,age=age,supplement=None,
               recorded={'input':500,'output':50,'shadow':1234},elapsed=100,cost_microusd=None,
               completed_meter=True,accepted=int(ok and not critical),ancestors=[t-age] if age else [])
    return stats.overlay([value],{value['id']:dict(stale=stale,critical=critical)})[0]


def prefix(n=200):
    return [dict(step=i,ok=i,stale=0,full=None,shadow=200*i,elapsed=45*i) for i in range(1,n+1)]


class Contrasts(unittest.TestCase):
    def test_paired(self):
        a,b=[row(i,'D',v) for i,v in enumerate([1,1,1,0,0],1)],[row(i,'B',v) for i,v in enumerate([1,0,0,1,0],1)]
        x=stats.paired(a,b[::-1])
        self.assertEqual((x['n'],x['win'],x['loss'],x['both'],x['neither'],x['paired_pp']),(5,2,1,1,1,20))

    def test_no_fake_missing(self):
        x=[row(1,'D',1),row(2,'D',0)]
        y=[row(2,'B',0)]
        self.assertEqual(stats.paired(x,y)['unmatched'],[1,0])
        self.assertIsNone(stats.paired(x,[]))
        self.assertRaises(ValueError,stats.paired,x+x,y)

    def test_censoring_sensitivity(self):
        a=[row(1,'D',0,status='timeout'),row(2,'D',0)]
        b=[row(1,'B',1),row(2,'B',0,status='lost')]
        x=stats.paired(a,b)
        self.assertEqual(x['missing_bounds'],[-100,0])
        self.assertEqual(x['paired_pp'],-50)
        self.assertIsNone(x['without_censoring']['pp'])

    def test_stale_is_not_implicit_critical(self):
        self.assertEqual(row(1,'C',1,stale=1)['accepted'],1)
        self.assertEqual(row(1,'C',1,critical=1)['accepted'],0)

    def test_non_event_and_unknown(self):
        a=[row(1,'B',1,stale=None),row(2,'B',0,stale=0),row(3,'B',1,stale=2),row(4,'B',0,stale=1)]
        e=stats.counter_event(a,'stale')
        self.assertEqual((e['events'],e['unknown'],e['count_all'],e['rate_bounds']),(3,1,None,[50,75]))
        self.assertIsNone(stats.annotation(a)['opportunities']['stale']['target']['pct_observed'])

    def test_relevant_opportunities(self):
        a=[row(i,'D',1,age=1) for i in (2,3,4)]+[row(1,'D',1)]
        self.assertEqual(stats.annotation(a)['chain']['stored']['n'],3)
        self.assertEqual(stats.annotation(a)['chain']['stored']['unknown'],3)
        self.assertEqual(stats.annotation(a)['opportunities']['reinvestigations']['target']['n'],3)

    def test_age(self):
        self.assertEqual([stats.age_band(i) for i in (None,1,9,10,11,25,26,50,51,100,101)],
                        ['none','1-9','1-9','10','11-25','11-25','26-50','26-50','51-100','51-100','101+'])

    def test_recent_not_old(self):
        captures=[row(200,a,a!='D0',s,age=60) for a in ('D','D0','D10') for s in range(1,9)]
        e=stats.contrasts([],captures)
        self.assertEqual((e['H'][200],e['M'][200],e['G'],e['Q']),(0,100,None,None))

    def test_probes_not_separate_projects(self):
        captures=[row(k,a,(a=='D' and (k==200 or s<5)) or (a=='D10' and k==10),s,age=1)
                  for k in (10,50,200) for a in ('D','D10','D0') for s in range(1,9)]
        e=stats.contrasts([],captures)
        self.assertEqual((e['H'][10],e['H'][50],e['H'][200],e['G']),(-50,50,100,50))
        self.assertIsNone(e['H'][100])
        e=stats.contrasts([],captures[:-3])
        self.assertIsNotNone(e['H'][200])
        self.assertIsNone(e['M'][200])

    def test_not_200(self):
        short=[row(t,a,a=='D') for t in range(1,200) for a in 'ABCD']
        self.assertIsNone(stats.contrasts(short,[])['Q'])
        self.assertIsNone(stats.contrasts(short,[])['L'])

    def test_Q_and_L(self):
        mx=[row(t,a,(a=='D' and t>150) or (a=='B' and t<=50)) for t in range(1,201) for a in 'ABCD']
        c=stats.contrasts(mx,[])
        self.assertEqual((c['Q'],c['L'],c['external']['A']['Q']),(0,200,25))

    def test_p95(self):
        self.assertEqual(stats.p95(list(range(1,21))),19)
        self.assertIsNone(stats.p95([]))


class Costs(unittest.TestCase):
    def test_deci_micros(self):
        self.assertEqual(facts.equiv(dict(input=120,cached=100,output=15,reasoning=10,written=0)),8000)
        self.assertIsNone(facts.equiv(dict(input=123,cached=10,output=17,written=10)))

    def test_payback_reversal(self):
        a,b=prefix(),prefix()
        for v in a:v['shadow']-=1
        a[19]['shadow']=b[19]['shadow']
        a[31]['stale']=3
        r=stats.payback(a,b,'shadow')
        self.assertEqual((r['first'],r['stable']),(1,33))
        self.assertEqual(stats.payback(a,b,'shadow',False)['stable'],21)
        self.assertIsNone(stats.payback(a,b,'full')['stable'])
        self.assertIsNone(stats.payback(a[:-1],b[:-1],'shadow')['stable'])

    def test_empty_or_unknown_cost(self):
        ok=dict(accepted=2,sum=10)
        for v in (dict(accepted=0,sum=45),dict(accepted=9,sum=None)):
            self.assertIsNone(stats.conditional(v,ok))
            self.assertIsNone(stats.conditional(ok,v))
        self.assertIsNone(stats.conditional(ok,dict(accepted=3,sum=0)))

    def test_failures_included(self):
        a=dict(accepted=4,sum=16)
        b=dict(accepted=2,sum=10)
        self.assertAlmostEqual(stats.conditional(a,b),20)
        self.assertEqual(stats.extra(a,b),3)
        self.assertIsNone(stats.extra(b,a))

    def test_group_before_mean(self):
        families={k:dict(E=v) for k,v in zip('abc',[20,20,-90])}
        r=stats.resample(families,repeats=32)
        self.assertAlmostEqual(r['metrics']['E']['mean'],-50/3)
        self.assertEqual(r['metrics']['E']['loo']['c'],20)
        self.assertIs(r['metrics']['E']['majority_loo'],False)

    def test_suppress_cheap_partial(self):
        s=[dict(recorded={k:100 for k in stats.NUMS},completed_meter=b) for b in (True,False)]
        m=stats.meters(s)['shadow']
        self.assertIsNone(m['total'])
        self.assertEqual((m['observed'],m['observed_lower_bound']),(100,200))

    def test_single_no_interval(self):
        v=stats.resample({'one':dict(H=50,E=None)})
        self.assertEqual(v['actual_draws'],0)
        self.assertIsNone(v['metrics']['H']['percentile95'])
        self.assertIsNone(v['metrics']['H']['loo']['one'])

    def test_unknown_family_not_zero(self):
        vector={'one':dict(H=5,E=None),'two':dict(H=-5,E=-3),'three':dict(H=5,E=3)}
        r=stats.resample(vector,repeats=128)
        self.assertIsNone(r['metrics']['E']['mean'])
        self.assertIsNone(r['metrics']['E']['percentile95'])
        self.assertLess(r['metrics']['E']['undefined_draws_fraction'],1)
        self.assertEqual(r,stats.resample(vector,repeats=128))


class OriginalInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.first=facts.rows(ROOT/'export/cal1/primary.jsonl')[0]

    def test_ledger(self):
        self.assertEqual(len(facts.read_run(ROOT,'cal1')[1]),4)
        self.assertEqual(len(facts.read_run(ROOT,'ref1')[1]),4)

    def test_reused_ids(self):
        seen=set()
        facts.read_run(ROOT,'cal1',seen)
        self.assertRaises(ValueError,facts.read_run,ROOT,'cal1',seen)

    def test_counter_drift(self):
        r=copy.deepcopy(self.first)
        r['usage'][0]['total']['cachedInputTokens']=10**7
        self.assertRaises(ValueError,facts.receipts,r)

    def test_shadow_tamper(self):
        r=copy.deepcopy(self.first)
        r['metering']['shadow_deci_microusd']+=1
        self.assertRaises(ValueError,facts.receipts,r)

    def test_cross_profile(self):
        r=copy.deepcopy(self.first)
        r['tools'].append('mempalace_search')
        self.assertRaises(ValueError,facts.validate_call,r,'A')

    def test_duplicate_key(self):
        self.assertRaises(ValueError,facts.parse,'{"id":"a","id":"b"}')

    def test_identical_request_not_assumed_free(self):
        r=copy.deepcopy(self.first)
        r['usage'][0]['seq']=1
        aligned,parts=facts.costs_by_operation(r,True)
        self.assertIs(aligned,False)
        self.assertFalse(any('shadow' in k for k in parts.values()))


if __name__=='__main__':unittest.main()
