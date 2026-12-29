from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
from clues import matching,labels,decision,describe,roster,controls


class ShortConditions(unittest.TestCase):
    def test_scoped_ids(self):
        def pair(task):
            return dict(task=task,claims=[dict(id='same',observations=[
                dict(characters=64,conditions=task+' condition',source='f')])])
        read=[dict(call=1,read=[pair('first'),pair('second')])]
        write=[dict(call=4,written=[dict(task='second',source='f',characters=64,conditions='second condition')])]
        item=dict(call=1,token='second',claim='same',matching_first_calls=[4])
        self.assertEqual(matching(item,read,write),['second condition'])
        with self.assertRaises(ValueError):matching(dict(item,token='first'),read,write)
        with self.assertRaises(ValueError):matching(dict(item,matching_first_calls=[2]),read,write)
        write[0]['written'][0]['source']='moved'
        with self.assertRaises(ValueError):matching(item,read,write)

    def test_anchors_and_alias(self):
        for run in ('hist02','hist05'):
            self.assertEqual(len(controls(run)),12)
            self.assertEqual(len(roster([dict(key='x',signature='z')]*2,run)),13)
            with self.assertRaises(ValueError):roster([dict(key='x',signature='z'),dict(key='x',signature='y')],run)

    def test_mixed_disagreement(self):
        a,b,c=(dict(detail=v,lesson=flag) for v,flag in (
             ('scope','stated'),('case','absent'),('topic','absent')))
        self.assertEqual(decision(a,b,c),dict(detail='unknown',lesson='absent'))
        self.assertEqual(decision(a,b,dict(b,lesson='unknown')),dict(detail='case',lesson='unknown'))
        self.assertEqual(decision(a,a,c),a)
        with self.assertRaises(ValueError):decision(a,b)

    def test_unknown_not_absent(self):
        row=labels(dict(id='x',detail='case',lesson='unknown'))
        other=labels(dict(id='y',detail='case',lesson='stated'))
        report=describe({'x':row,'y':other},['x','x','y'])
        self.assertEqual(report['n'],3)
        self.assertEqual(report['explicit_cases'],1)
        self.assertEqual(report['lesson'],{'stated':1,'unknown':2})
        with self.assertRaises(ValueError):labels(dict(id='z',detail='case',lesson='yes'))


if __name__=='__main__':unittest.main()
