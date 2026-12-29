"""Проверка маски на сериализации и реальных данных."""
from pathlib import Path
import sys
import unittest
BASE=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(BASE/'analysis'),str(BASE/'lab')]
from mask_screen import screen
from common import data


class Serialization(unittest.TestCase):
    def item(self,text):
        return (data({'field':[text]})+b'\n').decode()

    def test_from_markup(self):
        for leading in ('','+','-'):
            self.assertEqual(screen('sample.json',self.item('sql\n'+leading+'@'+'stage.name')),1)

    def test_actual_weight(self):
        contact='test'+'@'+'example.invalid'
        for prefix in ('','\n','\n+','\n-',r'\n'):
            with self.assertRaises(ValueError):screen('sample.json',self.item(prefix+contact))
        with self.assertRaises(ValueError):screen('sample.json',(data({contact:None})+b'\n').decode())

    def test_brands_and_roots(self):
        for text in ('continuum_recall','MemPalace','режим D','C:'+'\\'+'Users'+'\\'+'demo'):
            with self.assertRaises(ValueError):screen('sample.json',self.item(text))

    def test_not_applicable_to_fragments_or_changed_format(self):
        raw=r'sql\n'+'@'+'stage.name'
        with self.assertRaises(ValueError):screen('excerpt.txt',raw)
        with self.assertRaises(ValueError):screen('sample.json',self.item(raw))
        with self.assertRaises(ValueError):screen('sample.json',' '+self.item('ordinary'))
        self.assertEqual(screen('sample.json',self.item('ordinary')),0)


if __name__=='__main__':unittest.main()
