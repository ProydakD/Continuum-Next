"""Негативные проверки механизма на искусственных строках. Не являются материалом корпуса."""
import unittest
from unittest.mock import patch
from collections import defaultdict
from mine import graph, identify, basic
from dedup import temporal_chain
from qualify import license_family
from scope import fixture_pair, test_baseline, out_of_scope
from verify import first_appearance


class CorpusChecks(unittest.TestCase):
    def test_merge_precedes_side_branch_is_not_enough(self):
        raw=b'm tm 500 510 a s\ns ts 100 300 r\na ta 400 450 r\nr tr 10 20\n'
        with patch('mine.git',return_value=raw):
            _,chain,bounds=graph('x','m')
        self.assertEqual(chain,['r','a','m'])
        self.assertEqual(bounds['m'],(100,2))

    def test_only_commit_reference_is_not_a_source(self):
        c={'earliest_git_timestamp':8000}
        identify('r09','m','Fixes #12',c,{}, {})
        self.assertEqual(c['prior_evidence'],[])
        self.assertIsNone(c['requirement_existed_before_solution'])

    def test_archive_hour_must_be_closed_and_link_explicit(self):
        event={12:[{'file_hour':3600,'created':3700,'updated':3700}]}
        for t,link,eligible in [(7100,'Fixes #12',False),(7200,'Fixes #12',False),
                    (7201,'see #12',False),(7201,'Fixes #12',True)]:
            c={'earliest_git_timestamp':t}
            identify('r09','m',link,c,event,{})
            self.assertEqual(bool(c['prior_evidence']),eligible)
            self.assertIsNone(c['requirement_existed_before_solution'])

    def test_local_scopes(self):
        for key,text in [('r08','xr.open_dataset(path)'),('r09','pd.read_csv(x)'),('r10','exec(input)'),
                         ('r11','tsserver'),('r12','simulation'),('r13','runtime')]:
            self.assertTrue(out_of_scope(key,text))
        self.assertFalse(out_of_scope('r09','df.sort_index()'))

    def test_no_compiled_artifacts(self):
        rows=[b'1\t1\tpandas/core/frame.py',b'3\t0\tpandas/tests/test_index.py',b'2\t3\tpandas/extra.pyx']
        self.assertEqual(basic('r09','',rows),'compiled_or_configuration')
        self.assertEqual(basic('r09','',rows[:-1])['source_lines'],2)

    def test_only_matched_test_baselines(self):
        parent='packages/babel-parser/test/fixtures/case/'
        self.assertTrue(fixture_pair('r10',[parent+'input.js',parent+'output.json']))
        self.assertTrue(test_baseline('r10',parent+'output.json'))
        self.assertFalse(fixture_pair('r10',[parent+'input.js','output.json']))
        self.assertFalse(fixture_pair('r10',[parent+'output.json']))
        self.assertTrue(fixture_pair('r11',['tests/cases/compiler/a.ts','tests/baselines/reference/a.errors.txt']))
        self.assertFalse(fixture_pair('r11',['tests/cases/compiler/a.ts','tests/baselines/reference/b.errors.txt']))
        self.assertFalse(fixture_pair('r11',['tests/cases/compiler/a.ts','tests/baselines/reference/a.js']))

    def test_first_appearance_alternate_algorithm(self):
        raw=b'm 500 510 a s\ns 100 300 r\na 400 450 r\nr 10 20\n'
        ancestry=[dict(index=i,rev=r) for i,r in enumerate('ram')]
        with patch('verify.git',return_value=raw):
            self.assertEqual(first_appearance('x','m',ancestry),[(10,1),(400,1),(100,2)])

    def test_no_binary_or_too_large_change(self):
        self.assertEqual(basic('r09','',[b'-\t-\ttests/test.js']),'nontext_or_rename')
        self.assertEqual(basic('r09','',[b'300\t201\tlib/rules/one.js']),'churn')

    def test_bridge_includes_unselected_intervening_changes(self):
        history=[dict(rev=i,parents=[i-1],tree=i*2) for i in range(6)]
        cards=[dict(id=str(i),first_parent_index=i,next_rev=i,pre_rev=i-1,next_tree=i*2,pre_tree=(i-1)*2,
                    pre_manifest={'manifest_sha256':i-1},fix_manifest={'manifest_sha256':i}) for i in (1,5)]
        transitions=temporal_chain(cards,history)
        self.assertEqual(transitions[0]['bridge_first_parent'],[2,3,4])
        self.assertEqual(transitions[0]['after_rev'],4)
        self.assertEqual(transitions[-1]['after_rev'],5)
        cards[1]['pre_rev']=2
        with self.assertRaises(AssertionError):
            temporal_chain(cards,history)

    def test_license_name_alone_does_not_demonstrate_terms(self):
        self.assertEqual(license_family(b'MIT License'),'unknown')


if __name__=='__main__':
    unittest.main()
