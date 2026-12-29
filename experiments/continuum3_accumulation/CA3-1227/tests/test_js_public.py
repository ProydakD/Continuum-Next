from pathlib import Path
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
import js_public as p
from js_public_local import observe,patched
from facts import sha

RULE='sample'
CASE=dict(code='f()',count=1,opts=[],settings={},endColumn=None,output=None)
WARN=dict(ruleId=RULE,endColumn=4)
H='a'*64


def mark(case,msgs):
    return p.outcome(case,observe(RULE,case,msgs))


class TestExternal(unittest.TestCase):
    def test_strict_input(self):
        p.vet(CASE)
        p.vet(dict(CASE,settings={'module':True,'parserOptions':{'sourceType':'module'}}))
        for bad in [dict(count=True),dict(code='a\t'),dict(code='a'*421),dict(opts='x'),
                    dict(settings={'parser':'x'}),dict(settings={'parserOptions':{'env':1}}),
                    dict(endColumn=-2),dict(count=2,endColumn=3)]:
            with self.assertRaises(ValueError):
                p.vet(dict(CASE,**bad))

    def test_rule_and_parse(self):
        self.assertEqual(mark(CASE,[WARN]),'+')
        self.assertEqual(mark(CASE,[WARN,WARN]),'-')
        for d in [dict(fatal=True),dict(ruleId=None),dict(ruleId='other')]:
            self.assertEqual(mark(CASE,[d]),'?')
        self.assertEqual(mark(dict(CASE,count=0),[]),'+')
        self.assertEqual(mark(dict(CASE,count=0),[dict(fatal=True)]),'?')
        self.assertEqual(mark(dict(CASE,endColumn=4),[WARN]),'+')
        self.assertEqual(mark(dict(CASE,endColumn=3),[WARN]),'-')
        self.assertEqual(mark(dict(CASE,endColumn=3),[dict(ruleId=RULE)]),'-')

    def test_single_fix(self):
        c=dict(CASE,output='g()')
        self.assertEqual(mark(c,[WARN]),'-')
        for span,w,status in [([0,1],'g','+'),([0,1],'h','-'),([-1,1],'g','?'),
                              ([0,8],'g','?'),([1,0],'g','?'),([0,'1'],'g','?')]:
            self.assertEqual(mark(c,[dict(WARN,fix=dict(range=span,text=w))]),status)

    def test_two_fixes(self):
        fn=lambda l,r,x:dict(fix=dict(range=[l,r],text=x))
        self.assertEqual(patched('ABCDE',[fn(3,5,'5'),fn(0,1,'123')]),(True,sha(b'123BC5')))
        self.assertEqual(patched('ABCDE',[fn(3,5,'5'),fn(0,4,'123')]),(False,None))
        self.assertEqual(patched('ABC',[fn(1,1,'4'),fn(1,1,'1')]),(False,None))

    def test_control(self):
        self.assertEqual(p.classify('-','+'),'signal')
        self.assertEqual(p.classify('+','+'),'already')
        self.assertEqual(p.classify('-','-'),'different_reference')
        self.assertEqual(p.classify('?','+'),'unknown')
        self.assertEqual(p.together(['?','-']),'-')
        self.assertEqual(p.together(['+','?']),'?')
        self.assertEqual(p.together([]),'?')

    def test_control_and_repeats(self):
        states=[dict(arm=a,accepted=int(a in 'RBD'),edit=H) for a in p.ORDER]
        c=dict(item=dict(step=2,states=states,issue=22,url='case',rule=RULE),
               group='mixed',cases=[CASE,CASE])
        batch=[c]
        rows=[]
        for q,s,i in p.experiments(batch):
            obs=observe(RULE,CASE,[] if s['arm']=='S' else [WARN])
            if s['arm']=='A' and i==3:
                obs['trace']=H
            rows.append(dict(p.coords(q,s,i),ms=10,start_ms=i,observations=[obs,observe(RULE,CASE,[WARN])]))
        a=p.assess(batch,rows)
        self.assertEqual(a['technical'],[[2,1,'A','unstable']])
        self.assertEqual(a['steps'][0]['joint'],'-+?+++')
        self.assertEqual(a['combined']['signal_steps']['n'],1)
        self.assertEqual(a['combined']['all_examples']['n'],2)
        self.assertEqual(a['combined']['controls'],{'signal':1,'already':1})
        rows[0]['step']=7
        with self.assertRaises(ValueError):
            p.assess(batch,rows)

    def test_sensitive_data_rejected(self):
        with self.assertRaises(ValueError):
            p.outcome(CASE,dict(observe(RULE,CASE,[WARN]),message='not allowed'))
        with self.assertRaises(ValueError):
            p.outcome(CASE,dict(status='container',trace=H,extra='x'))


if __name__=='__main__':unittest.main()
