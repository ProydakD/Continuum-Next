"""Одинаковые правила оценки, непересекающиеся описи и имена двух отдельных рядов."""
import sys
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'analysis'))
import panels
import eslpanels


class SeparateSeries(unittest.TestCase):
    def test_namespace_only(self):
        initial=(ROOT/'analysis/panels.py').read_bytes()
        mapped=initial.replace(b'hist_',b'esl_').replace(b'histpanel',b'eslpanel')
        mapped=mapped.replace(b"('panels-'+layer",b"('esl-panels-'+layer")
        self.assertEqual(mapped,(ROOT/'analysis/eslpanels.py').read_bytes())

    def test_coverage(self):
        population={f'{i:020x}':i for i in range(1080)}
        for part,letters in [(population,'ab'),(dict(list(population.items())[:401]),'c')]:
            left=panels.sliced(population,part,letters)
            right=eslpanels.sliced(population,part,letters)
            self.assertFalse(left.keys()&right.keys())
            self.assertEqual({name.replace('hist_','esl_'):group for name,group in left.items()},right)

    def test_separate_journal(self):
        self.assertNotEqual(panels.SUITE,eslpanels.SUITE)
        self.assertFalse(set(panels.COLLECTION.values())&set(eslpanels.COLLECTION.values()))
        for layer in ('initial','third'):
            self.assertNotEqual(panels.record(ROOT,layer),eslpanels.record(ROOT,layer))
        with self.assertRaises(ValueError):eslpanels.selection(ROOT,'hist_a1')
        with self.assertRaises(ValueError):panels.selection(ROOT,'esl_b6')


if __name__=='__main__':unittest.main()
