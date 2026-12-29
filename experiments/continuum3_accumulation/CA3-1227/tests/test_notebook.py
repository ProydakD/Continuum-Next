"""Граница точных следов темы и сохранения конкретной версии, без MCP и закрытых ответов."""
import sys
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
from facts import digest
import notebook as n


def fixture(notes):
    return [dict(step=i,line=list(current),words=[str(i),'shared'],new=[str(i)],
                 snapshot=f'v{i}',version=[f'v{v}' for v in current],term=[str(v) for v in current])
            for i,current in enumerate(notes,1)]


class Notebook(unittest.TestCase):
    def test_feature_words(self):
        words=n.terms('CAT 2long a001 Abcd _x_y quite-long M12m ' + 'y'*80)
        self.assertEqual(words,n.terms('ABCD _X_y QUIte-Long M12m'))
        self.assertEqual(len(words),4)
        self.assertNotIn(digest(['word','abc']),words)

    def test_significant_lines(self):
        self.assertEqual(len(n.lines('# '+'x'*35+'\n'+'y'*31+'\n '+'z'*32+'\n'+'z'*32)),1)
        self.assertEqual(n.lines('<!--'+' '*100+'-->'),set())

    def test_disappearance_and_reintroduction(self):
        series=fixture([{1},{2},{1,2,3}])
        x=n.survival(series)
        for tag in n.SIGNALS:
            self.assertEqual(x[0][tag],dict(introduced=True,present=True,continuous=False))
            self.assertTrue(x[1][tag]['continuous'])
            self.assertTrue(x[2][tag]['continuous'])

    def test_ambiguity_only_in_prefix(self):
        series=fixture([{1},{2},{1,2,3}])
        series[-1]['words'].append('1')
        self.assertTrue(n.survival(series[:2])[0]['term']['introduced'])
        self.assertFalse(n.survival(series)[0]['term']['introduced'])

    def test_edited_note_no_disappearing_claim(self):
        old={'sha256':'a','line':[],'version':[]}
        new={'sha256':'b','line':['y'],'version':['v1']}
        p={'step':1,'id':'id'}
        write=dict(index=1,name='handoff_write',write=True)
        result=n.operation(p,new,old,[write])
        self.assertTrue(result['full_without_read'])
        self.assertFalse(result['eligible_full'])
        self.assertFalse(result['lost_all_lines'])
        self.assertFalse(result['eligible_version'])
        with self.assertRaises(ValueError):n.operation(p,new,old,[])

    def test_exact_rewrite(self):
        old={'sha256':'a','line':['z'],'version':['v1']}
        new={'sha256':'b','line':['y'],'version':['v2']}
        read=dict(index=1,whole=True,error=False,write=False)
        edit=dict(index=2,write=True,name='handoff_write')
        result=n.operation({'step':2,'id':'id'},new,old,[read,edit])
        self.assertFalse(result['full_without_read'])
        self.assertTrue(result['lost_all_lines'] and result['lost_all_versions'])

    def test_no_successful_write(self):
        old={'sha256':'a','line':['z'],'version':['v1']}
        x=n.operation({'step':2,'id':'id'},old,old,[dict(index=1,error=True,write=False)])
        self.assertTrue(x['no_write'])
        self.assertEqual(x['common_long_lines'],1)
        self.assertFalse(x['changed'])


if __name__=='__main__':unittest.main()
