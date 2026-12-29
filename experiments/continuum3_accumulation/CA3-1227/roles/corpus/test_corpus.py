"""Негативные проверки механизма на искусственных строках. Не являются материалом корпуса."""
import unittest
from unittest.mock import patch
from collections import defaultdict
from mine import graph, identify, basic
from dedup import temporal_chain
from qualify import license_family


class CorpusChecks(unittest.TestCase):
    def test_merge_precedes_side_branch_is_not_enough(self):
        raw=b'm tm 500 510 a s\ns ts 100 300 r\na ta 400 450 r\nr tr 10 20\n'
        with patch('mine.git',return_value=raw):
            _,chain,bounds=graph('x','m')
        self.assertEqual(chain,['r','a','m'])
        self.assertEqual(bounds['m'],(100,2))

    def test_only_commit_reference_is_not_a_source(self):
        c={'earliest_git_timestamp':8000}
        identify('p05','m','Fixes #12',c,{}, {})
        self.assertEqual(c['prior_evidence'],[])
        self.assertIsNone(c['requirement_existed_before_solution'])

    def test_archive_hour_must_be_closed_and_link_explicit(self):
        event={12:[{'file_hour':3600,'created':3700,'updated':3700}]}
        for t,link,eligible in [(7100,'Fixes #12',False),(7200,'Fixes #12',False),
                    (7201,'see #12',False),(7201,'Fixes #12',True)]:
            c={'earliest_git_timestamp':t}
            identify('p05','m',link,c,event,{})
            self.assertEqual(bool(c['prior_evidence']),eligible)
            self.assertIsNone(c['requirement_existed_before_solution'])

    def test_no_django_inference_from_github(self):
        c={'earliest_git_timestamp':8000}
        identify('p01','m','Fixed #123',c,{}, {})
        self.assertEqual(c['prior_evidence'],[])
        self.assertTrue(c['requirement_refs'][0]['url'].startswith('https://code.djangoproject.com/ticket/'))

    def test_no_binary_or_too_large_change(self):
        self.assertEqual(basic('p05','',[b'-\t-\ttests/test.js']),'nontext_or_rename')
        self.assertEqual(basic('p05','',[b'300\t201\tlib/rules/one.js']),'churn')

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
