"""Отдельный лимит времени. Только статический план и искусственный счёт для контрольной проверки."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
from facts import data,emit,load,rows,sha,filehash
import owner_window as w
import administrative as primary
import terminal_window as terminal


class AuthorizedWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan=rows(ROOT/'reg/hist02/plan.jsonl')
        cls.lines=[data({k:r[k] for k in ('id','snapshot','task','judge')})+b'\n' for r in cls.plan]
        cls.stream=b''.join(cls.lines)

    def cut(self,n,at,allowed=True):
        count=sum(p['wave']<=n for p in self.plan)
        return dict(run='hist02',wave=n,allowed=allowed,sealed=count,files={'sealed.jsonl':sha(b''.join(self.lines[:count]))},
                    anchor={'head':str(n)},at_unix=at,free_bytes=terminal.DISK,resource_ready=True,issues_by_check=0)

    def setUp(self):
        self.a=self.cut(227,primary.FIRST-210)|dict(first_stop=primary.FIRST,second_stop=primary.SECOND)
        self.b=self.cut(231,primary.SECOND-290,False)|dict(prior_stop=primary.SECOND,end=terminal.END)
        self.c=self.cut(231,primary.SECOND-270)|dict(not_before=primary.SECOND,end=w.END)
        self.obs=[dict(p,started_ms=((primary.FIRST-1000 if p['wave']<=227 else
                        primary.SECOND-600 if p['wave']<=231 else primary.SECOND+1)*1000),
                       accepted=0,strict=0,automatic=0,s1=0,unresolved=0,human={'critical':0}) for p in self.plan]

    def test_denial_of_previous_permission_is_not_rewritten(self):
        self.assertFalse(terminal.eligible(self.a,self.b))
        self.assertTrue(w.possible(self.a,self.b,self.c))
        old,new=w.verify_extension(self.a,self.b,self.c,self.plan,self.obs)
        self.assertEqual((len(old),len(new)),(1027,53))
        self.assertEqual(terminal.verify_times(self.a,self.b,old)[1],[])
        self.assertRaises(ValueError,terminal.verify_times,self.a,self.b,self.obs)

    def test_new_limit_does_not_override_previously_missing_resources(self):
        for i in range(3):
            for bad in (dict(resource_ready=False),dict(free_bytes=0)):
                cuts=[self.a,self.b,self.c]
                cuts[i]=cuts[i]|bad
                self.assertFalse(w.possible(*cuts))
        self.assertFalse(w.possible(self.a,self.b,self.c|dict(at_unix=w.END-primary.MARGIN)))

    def test_first_time_too_short_no_access_to_initial_reserve(self):
        a=self.a|self.cut(221,primary.FIRST-100,False)
        b=self.b|self.cut(221,primary.FIRST-70,False)
        c=self.c|self.cut(221,primary.FIRST-55)
        self.assertTrue(w.possible(a,b,c))
        self.assertFalse(w.possible(a,b|dict(wave=222),c))
        self.assertFalse(w.possible(a|dict(at_unix=primary.FIRST-500),b,c))

    def test_already_eligible_first_use_the_registered_probes(self):
        b=self.b|self.cut(232,primary.SECOND-80)
        c=self.c|self.cut(232,primary.SECOND-50)
        self.assertFalse(w.possible(self.a,b,c))
        c=c|self.cut(239,terminal.END-100)|dict(not_before=terminal.END)
        self.assertTrue(w.possible(self.a,b,c))
        self.assertFalse(w.possible(self.a,b,c|dict(wave=240)))
        self.assertFalse(w.possible(self.a,b,c|dict(at_unix=terminal.END-430)))

    def test_changed_sequence_or_earlier_issuance_fails(self):
        def reject(obs):
            self.assertRaises(ValueError,w.verify_extension,self.a,self.b,self.c,self.plan,obs)
        reject(self.obs[:-1])
        reject(self.obs[:1010]+self.obs[1011:])
        reject(self.obs+[self.obs[-1]])
        for i,changes in ((1027,dict(started_ms=primary.SECOND*1000-1)),
                          (1079,dict(started_ms=w.END*1000)),(100,dict(arm='U'))):
            obs=self.obs.copy()
            obs[i]=obs[i]|changes
            reject(obs)

    def test_noncalendar_pause(self):
        self.assertFalse(w.possible(self.a,self.b|dict(at_unix=primary.SECOND-500),self.c))
        self.assertFalse(w.possible(self.a,self.b|dict(wave=227),self.c|dict(wave=227)))
        self.assertFalse(w.possible(self.a,self.b,self.c|dict(at_unix=self.b['at_unix']-1)))

    def test_prior_offline_program_on_prefix_before_full_population(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            directory=root/'journal'
            directory.mkdir()
            sealed=root/'export/hist02/sealed.jsonl'
            plan=root/'reg/hist02/plan.jsonl'
            sealed.parent.mkdir(parents=True)
            plan.parent.mkdir(parents=True)
            plan.write_bytes((ROOT/'reg/hist02/plan.jsonl').read_bytes())
            h=filehash(plan)
            sealed.write_bytes(self.stream)
            def put(path,contents):
                f=directory/(path+'.json')
                f.write_bytes(data(contents))
                return filehash(f)
            for s in (self.a,self.b,self.c):
                s['plan_sha256']=h
                put('hist02-%03d'%s['wave'],s['anchor'])
            a=put('schedule-cut',self.a)
            b=put('terminal-cut',self.b|dict(first_cut_sha256=a))
            g=put('owner-time-ready',{})
            put('owner-cut',self.c|dict(first=a,second=b,policy=g))
            original,final=w.measured(root,self.obs)
            self.assertEqual(original['observed'],final['prior'])
            self.assertEqual(original['late_assignments'],0)
            self.assertEqual(final['added_roles'],dict(main=4,rebuild=1,probe=48))
            self.assertIsNone(final['prior']['effects']['H'][200])
            self.assertEqual(final['observed']['effects']['H'][200],0)
            self.assertIsNone(final['prior']['effects']['Q'])
            self.assertEqual(final['observed']['effects']['Q'],0)
            # Повторный автономный расчёт до 14:10 при полном составе: никакой новой выдачи.
            b_cut=self.b|self.cut(240,primary.SECOND-290,False)|dict(first_cut_sha256=a,resource_ready=False)
            put('hist02-240',b_cut['anchor'])
            b=put('terminal-cut',b_cut)
            c_cut=self.c|self.cut(240,primary.SECOND-260,False)|dict(first=a,second=b,policy=g,resource_ready=False)
            put('owner-cut',c_cut)
            for x in self.obs[1027:]:x['started_ms']=(primary.SECOND-400)*1000
            earlier,whole=w.measured(root,self.obs)
            self.assertEqual(whole['added'],0)
            self.assertEqual(earlier['observed'],whole['observed'])
            # Прежнее позднее окно работает без изменения кода и независимо от новой причины.
            b_cut=self.b|self.cut(232,primary.SECOND-290,True)|dict(first_cut_sha256=a)
            put('hist02-232',b_cut['anchor'])
            b=put('terminal-cut',b_cut)
            c_cut=self.c|self.cut(240,terminal.END-260,False)|dict(first=a,second=b,policy=g,
                      resource_ready=False,not_before=terminal.END)
            put('owner-cut',c_cut)
            for x in self.obs[1032:]:x['started_ms']=(primary.SECOND+10)*1000
            earlier,whole=w.measured(root,self.obs)
            self.assertEqual(earlier['late_assignments'],48)
            self.assertEqual(whole['added'],0)
            # Реальное различие неполных и полных проб не заполняется нулями.
            c_cut=self.c|self.cut(238,terminal.END-260,True)|dict(first=a,second=b,policy=g,not_before=terminal.END)
            put('hist02-238',c_cut['anchor'])
            put('owner-cut',c_cut)
            for x in self.obs[-12:]:x['started_ms']=(terminal.END+10)*1000
            earlier,whole=w.measured(root,self.obs)
            self.assertEqual(earlier['late_assignments'],36)
            self.assertEqual(whole['added'],12)
            self.assertIsNone(earlier['observed']['effects']['H'][200])
            self.assertEqual(whole['observed']['effects']['H'][200],0)
            sealed.write_bytes(self.stream.replace(b'"task":',b'"task": ',1))
            self.assertRaisesRegex(ValueError,'third snapshot changed',w.measured,root,self.obs)


if __name__=='__main__':unittest.main()
