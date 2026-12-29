"""Формальные признаки в момент остановки. Тестовые данные не входят в измерения."""
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
from cutoffs import corroboration,difference,digest,fingerprint,timeline


def sequence(*names):
    calls=[]
    for i,op in enumerate(names,1):
        command={'e':'edit_file','v':'run_checks','w':'store','q':'search','r':'read_file'}
        x=dict(index=i,name=command[op[0]],error=op.endswith('!'),memory=op[0] in 'wq',elapsed=7,write_receipt=op=='w')
        if op[0]=='v' and not x['error']:x['failed']=int(op.endswith('-'))
        calls.append(x)
    return calls


def obs(t,arm,result):
    return dict(step=t,slot=0,arm=arm,timeout=result is None,accepted=int(bool(result)),
                visible_ok=arm=='D',memory_tail=arm=='D',corroborated=False)


def signed(ok):
    return dict(same=True,checked_submission=True,verdict=dict(success=ok))


class Cutoffs(unittest.TestCase):
    def setUp(self):
        self.case=dict(id='mine',task='b',judge='j',snapshot='s',step=5,slot=0)
        files={'a':'v'}
        self.patch=dict(touched=files,comparisons={'reference':dict(target_sha=digest(files),exact=True,target_lines=5)})
        self.key=fingerprint(self.case,files)

    def test_only_checks_after_last_applied_change(self):
        result=timeline(sequence('e','v','e','q'),True)
        self.assertEqual(result['visible'],'no_check')
        self.assertFalse(result['memory_tail'])

    def test_failed_edit_not_save(self):
        r=timeline(sequence('e','v','e!','q'),True)
        self.assertTrue(r['visible_ok'])
        self.assertEqual(r['last_edit'],1)
        self.assertFalse(r['memory_tail'])

    def test_no_patch_even_if_edit_succeeds(self):
        m=timeline(sequence('e','e','v','w'),False)
        self.assertEqual(m['visible'],'no_patch')
        self.assertFalse(m['memory_tail'])

    def test_error_or_failed_check_separate(self):
        for command,expected in [('v!','tool_error'),('v-','fail')]:
            r=timeline(sequence('e','v',command,'w'),True)
            self.assertFalse(r['visible_ok'])
            self.assertEqual(r['visible'],expected)

    def test_tail_includes_service_errors(self):
        r=timeline(sequence('e','r','v','q','w!','w'),True)
        self.assertTrue(r['memory_tail'])
        self.assertEqual((r['memory_after'],r['tail_ms'],r['tail_writes']),(3,21,1))

    def test_tail_must_not_be_empty_or_mixed(self):
        for tail in [[],['q','r'],['r','w']]:
            self.assertFalse(timeline(sequence('e','v',*tail),True)['memory_tail'])

    def test_checked_patch_not_self_credit(self):
        r=corroboration(self.case,self.patch,{self.key:[('mine',0,signed(0)),('other',1,signed(1))]})
        self.assertTrue(r['corroborated'])
        self.assertEqual(r['verified_positive'],['other'])
        self.assertEqual(r['targets'],{'reference':5})

    def test_repeated_conflicting_outcome(self):
        r=corroboration(self.case,self.patch,{self.key:[('other',0,signed(0))]})
        self.assertTrue(r['conflict'])
        self.assertFalse(r['corroborated'])

    def test_same_bytes_changed_snapshot(self):
        blank=self.patch|dict(comparisons={})
        for name,value in [('task','c'),('snapshot','s2'),('judge','j2'),('step',15),('slot',4)]:
            k=fingerprint(self.case|{name:value},blank['touched'])
            self.assertFalse(corroboration(self.case,blank,{k:[('other',1,signed(1))]})['corroborated'])

    def test_incomplete_or_inconsistent_repeat(self):
        for earlier in [None,signed(1)|dict(same=False),signed(1)|dict(checked_submission=False),signed(0)]:
            r=corroboration(self.case,self.patch,{self.key:[('peer',1,earlier)]})
            self.assertFalse(r['corroborated'])
            self.assertEqual(r['unverifiable'],['peer'])

    def test_positive_negative_and_tied_cutoffs(self):
        values=[(1,0),(1,None),(None,1),(None,None),(None,0),(1,0)]
        pairs=[obs(i+1,arm,x) for i,group in enumerate(values) for arm,x in zip('DB',group)]
        result=difference(pairs+[obs(7,'D',1)],'B')
        self.assertEqual(result['pairs'],6)
        self.assertEqual(result['net'],2)
        self.assertAlmostEqual(result['points'],100/3)
        count=result['counts']
        self.assertEqual((count['both_at_limit'],count['D_lost'],count['other_lost']),(1,1,1))
        self.assertEqual(count['D_lost_memory_tail'],1)
        self.assertEqual(count['other_lost_visible_ok'],0)

    def test_reject_inconsistent_receipt_and_missing_call(self):
        with self.assertRaises(ValueError):timeline(sequence('q','v'),True)
        with self.assertRaises(ValueError):timeline(sequence('v','e')[1:],True)
        self.patch['comparisons']['reference']['exact']=False
        with self.assertRaises(ValueError):corroboration(self.case,self.patch,{})


if __name__=='__main__':unittest.main()
