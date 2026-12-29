"""Форма ответа D, точное происхождение условий и независимость ветвей."""
import sys
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
import metadata_trace as mt


def reading(phrase,*,source='src',task='g',state='recheck',title=None,body='',evidence=''):
    fact=dict(id='claim',action=state,text=body,
              evidence=[dict(conditions=phrase,source=source,text=evidence)])
    entry=dict(task_id=task,claims=[fact],head='0'*64,title=title)
    return list(mt.read_claims({'current':{'matches':[entry]}}))


def appended(previous,phrase,which='early',source='src',task='g',index=2):
    confirmed=mt.write_claims(dict(name='continuum_remember'),dict(conditions=phrase,source=source),dict(task_id=task))
    return mt.update(previous,which,[dict(written=confirmed,call=index)])


def one(history,items,tag='prior',author='early'):
    entry=items[0]
    fact=entry['claims'][0] if entry['claims'] else None
    hit=dict(tag=tag,call=9,token=entry['task'],header_bytes=entry['head_bytes'],
             action=fact['action'] if fact else 'no_claim',text_bytes=fact['text'] if fact else 0,
             step=3,lag=17 if tag=='prior' else None,by=author,target=tag=='prior')
    return list(mt.assertions([dict(call=9,read=items)],[hit],history,'later'))[0]


class Metadata(unittest.TestCase):
    def setUp(self):
        self.text='я'*32
        self.first=appended({},self.text)

    def test_digest_is_not_a_title(self):
        item=one(self.first,reading(self.text))
        self.assertTrue(item['head_digest'] and item['exact_early_32'])
        self.assertEqual(item['longest'],32)
        self.assertEqual(item['matching_first_calls'],[2])
        self.assertFalse(any(item[k] for k in ('title','evidence_text','claim_text')))

    def test_threshold_is_not_bytes(self):
        short=self.text[:-1]
        item=one(appended({},short),reading(short))
        self.assertTrue(item['exact'])
        self.assertFalse(item['exact_early_32'])

    def test_changed_source_task_or_material_is_not_identical(self):
        for value in (reading(self.text,task='j'),reading(self.text,source='dst'),reading(self.text.upper())):
            self.assertFalse(one(self.first,value)['exact'])

    def test_later_write_is_not_initial(self):
        other='л'*40
        newer=appended(self.first,other,which='revised')
        self.assertFalse(one(self.first,reading(other))['exact'])
        item=one(newer,reading(other))
        self.assertTrue(item['exact'])
        self.assertFalse(item['exact_early_32'])

    def test_no_self_credit(self):
        for flag in ('current_write','unmatched'):
            self.assertFalse(one(self.first,reading(self.text),tag=flag)['exact'])

    def test_no_claim(self):
        bare=list(mt.read_claims({'matches':[dict(task_id='g',head='unknown',title='t')]}))
        item=one(self.first,bare)
        self.assertTrue(item['title'])
        self.assertFalse(item['head_digest'])
        self.assertIsNone(item['claim'])
        self.assertEqual(item['action'],'no_claim')

    def test_distinct_units(self):
        item=one(self.first,reading(self.text))
        allowed=one(self.first,reading(self.text,state='use',body='abc',evidence='def'))
        total=mt.aggregate([item,item,item|dict(id='second'),allowed])
        self.assertTrue(allowed['claim_text'] and allowed['evidence_text'])
        self.assertEqual(total['positions']['all'],4)
        self.assertEqual([total[k]['exact_early_32'] for k in ('positions','sessions','unique_tasks')],[3,2,1])

    def test_task_observation(self):
        entries=[dict(kind='claim'),dict(kind='evidence',conditions=self.text,source='src')]
        confirmed=mt.write_claims(dict(name='continuum_task'),dict(arguments=dict(entries=entries)),
                                  dict(task=dict(id='g')))
        prior=mt.update({},'early',[dict(call=11,written=confirmed)])
        self.assertEqual(one(prior,reading(self.text))['matching_first_calls'],[11])

    def test_unmatched_action_breaks_join(self):
        with self.assertRaisesRegex(ValueError,'different origin'):
            list(mt.assertions([dict(call=9,read=reading(self.text))],[],self.first,'unmarked'))
        with self.assertRaisesRegex(ValueError,'unaccounted action'):
            list(mt.assertions([],[{}],self.first,'unmarked'))


if __name__=='__main__':unittest.main()
