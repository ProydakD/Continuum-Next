"""Проверки независимого пересчёта достижимости и маркеров без моделей и MCP."""
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
from facts import digest
import lookup as m
import lookup_local as live


def prompts():
    return dict(level=25,queries=[
        dict(step=s,slot=t,phrases={'P':digest('text'),'I':digest('word')},source={'targets':targets})
        for s,t,targets in [(1,0,[1]),(15,0,[15]),(21,0,[21]),(25,1,[1,21]),(25,2,[])]],
        arms={k:dict(by_id={} if k=='D0' else {digest('x'):1,digest('y'):21}) for k in m.GROUPS})


def responses(meta,arm):
    return [dict(request=req,error=False,missing=False,hits=[],bytes=2,response=digest('ok'),
                 input=digest(req),us=1) for req in m.request_order(meta,arm)]


def events(meta,arm,items):
    return {(r['step'],r['slot'],r['style'],r['group']):r for r in m.events(meta,arm,items)}


class Markers(unittest.TestCase):
    def setUp(self):
        self.info=prompts()

    def test_phrase(self):
        text=m.query(' \n ß тест \t one-two   end_more 1234567890 xxxxxxxx '+'z'*300)
        self.assertEqual(len(text['P']),250)
        self.assertEqual(text['I'],'end_more')
        self.assertEqual(m.query('запрос')['I'],'запрос')
        self.assertEqual(m.query('a aaa bbb')['I'],'aaa')

    def test_normalize_b(self):
        body='a'*32
        hits=live.projection('handoff_read','# '+'t'*80+'\nshort\n '+body+'\n'+body)
        self.assertEqual(len(hits),1)
        self.assertEqual(hits[0]['flags'],['text'])

    def test_d_no_permission(self):
        result={'matches':[dict(task_id='x',head='h'*64,claims=[
            dict(id='z',action='recheck',evidence=[dict(conditions='в'*32)])])]}
        match=live.projection('continuum_context',result)[0]
        self.assertFalse(match['authorized'])
        self.assertEqual(match['flags'],['conditions32','recheck'])
        result['matches'][0]['claims'][0]['text']='bad'
        with self.assertRaises(ValueError):live.projection('continuum_context',result)

    def test_c_identifiers(self):
        codes=live.markers('mempalace_add_drawer',{},dict(chunk_ids=['t','x'],drawer_id='y'))
        self.assertEqual(set(codes.values()),{'t','x','y'})

    def test_id_only(self):
        meta=self.info
        items=responses(meta,'D')
        for s in items:
            if s['request']['step']==1 and s['request']['style']=='address':
                s['hits']=[dict(id=digest('y'),flags=['text'],authorized=True)]
        x=events(meta,'D',items)
        self.assertFalse(x[1,0,'address','old']['hit'])
        self.assertTrue(x[1,0,'address','old']['marker'])
        self.assertFalse(x[25,1,'address','last_probes']['hit'])

    def test_partial_and_edge(self):
        items=responses(self.info,'C')
        for s in items:
            if s['request']['step']==25:
                s['hits']=[dict(id=digest('y'),flags=['text'])]
        x=events(self.info,'C',items)
        self.assertIn((15,0,'P','boundary'),x)
        self.assertNotIn((15,0,'P','recent'),x)
        self.assertNotIn((25,2,'P','last_probes'),x)
        self.assertTrue(x[25,1,'I','last_probes']['hit'])
        self.assertFalse(x[25,1,'I','old_probes']['hit'])

    def test_empty(self):
        items=responses(self.info,'D0')
        expected=list(m.request_order(self.info,'D0'))
        m.valid(items,expected,'D0')
        items[0]['hits']=[dict(id=digest('x'),flags=[])]
        with self.assertRaises(ValueError):m.valid(items,expected,'D0')

    def test_no_swapping_or_loss(self):
        items=responses(self.info,'B')
        expected=list(m.request_order(self.info,'B'))
        with self.assertRaises(ValueError):m.valid(items[1:],expected,'B')
        with self.assertRaises(ValueError):m.valid(items[::-1],expected,'B')

    def test_instability(self):
        result={a:[responses(self.info,a),responses(self.info,a)] for a in m.GROUPS}
        result['C'][1][0]['hits']=[dict(id=digest('x'),flags=['text'])]
        result['B'][0][0]['error']=True
        result['B'][1][0]['error']=True
        summary,details=m.summarize(self.info,result)
        count=summary['reliability']['C']
        self.assertEqual(count['calls']-1,count['same_projection'])
        old=next(r for r in summary['series'] if r['arm']=='B' and r['group']=='old' and r['style']=='P')
        self.assertEqual((old['hit'],old['unknown_if_no_hit']),(0,1))
        self.assertFalse(any(x['hit'] for x in details))

    def test_missing_is_not_a_technical_error(self):
        items=responses(self.info,'C')
        items[-1]['missing']=True
        expected=list(m.request_order(self.info,'C'))
        m.valid(items,expected,'C')
        items[-1]['error']=True
        with self.assertRaises(ValueError):m.valid(items,expected,'C')

    def test_incomplete_mapping(self):
        items=responses(self.info,'B')
        items[0]['hits']=[dict(id=digest('x'),flags=['conditions32'])]
        with self.assertRaises(ValueError):m.valid(items,list(m.request_order(self.info,'B')),'B')


if __name__=='__main__':unittest.main()
