from pathlib import Path
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
import esl_boundaries as edge


def recorded(step,*msgs):
    return edge.signal(step,[dict(v,ruleId=edge.SUBJECTS[step][1]) for v in msgs])


class TestBoundaries(unittest.TestCase):
    def test_definitions(self):
        for step in (66,108,116,195):
            self.assertEqual(len(edge.cases(step)),2)
            self.assertEqual(edge.cases(step)[0]['rule'],edge.SUBJECTS[step][1])
        self.assertTrue(recorded(66)['indicator'])
        self.assertFalse(recorded(66,{})['indicator'])
        self.assertFalse(recorded(116)['indicator'])
        self.assertTrue(recorded(116,{})['indicator'])
        self.assertTrue(recorded(108,dict(line=2,message='NaN spaces'))['indicator'])
        self.assertFalse(recorded(108,dict(line=1,message='NaN spaces'))['indicator'])
        self.assertTrue(recorded(195,dict(suggestions=[dict(messageId='suggestUnicodeFlag')]))['indicator'])
        self.assertFalse(recorded(195,dict(suggestions=[dict(messageId='other')]))['indicator'])

    def test_infrastructure(self):
        self.assertEqual(edge.signal(108,[dict(fatal=True)])['status'],'parse_config')
        self.assertEqual(edge.signal(116,[dict(ruleId='other')])['status'],'other_rule')

    def test_three(self):
        states=[dict(arm=a,edit='f'*64) for a in edge.samples.ORDER]
        q=dict(item=dict(step=116,issue=1,states=states),focus='D')
        trial=[]
        for s in states:
            for n in (1,2,3):
                x=recorded(116,dict(line=2 if n==3 and s['arm']=='B' else 1))
                trial.append(dict(edge.coords(q,s,n),ms=1,start_ms=n,observations=[x,recorded(116)]))
        result=edge.assess([q],trial)
        self.assertEqual(result['unknown'],dict(unstable=1))
        self.assertEqual(result['matrix'][0]['pattern'],'+++?++')
        self.assertEqual(result['matrix'][1]['pattern'],'------')
        trial[0]['observations'][0]['message']='not allowed'
        with self.assertRaises(ValueError):edge.assess([q],trial)

    def test_reorder(self):
        q=dict(item=dict(step=66,issue=1,states=[]),focus='D')
        with self.assertRaises(ValueError):edge.assess([q],[])
        q['item']['states']=[dict(arm=a,edit='f'*64) for a in 'SRABDC']
        with self.assertRaises(ValueError):edge.assess([q],[{}]*18)


if __name__=='__main__':unittest.main()
