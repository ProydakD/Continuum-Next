from pathlib import Path
import tempfile
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
from reading import LinkCheck,article,inline,link,matrix,metric


class Reading(unittest.TestCase):
    def test_links(self):
        for value in ('javascript:alert','//example.org/page','http://example.org','private/secret',
                      'a\\b.md','../up.md','private%2fother','https://someone@example.org/page'):
            with self.assertRaises(ValueError):link(value)
        self.assertIn('href="RUN.md"',inline('[Описание](RUN.md)'))
        self.assertEqual(metric(None),'—')
        self.assertEqual(metric(-12.5),'−12,5 п.п.')

    def test_markup(self):
        self.assertEqual(inline('<input>**ok**'), '&lt;input&gt;<strong>ok</strong>')
        self.assertEqual(inline(chr(96)+'<i>'+chr(96)), '<code>&lt;i&gt;</code>')
        with self.assertRaises(ValueError):article('# Т\n## Раздел\n![фото](https://example.com/image.svg)')
        with self.assertRaises(ValueError):matrix(['| ABC |','| --- |','| 1 | 2 |'],'x')

    def test_structural_parity(self):
        sample='# Название\n## Раздел\n### Часть\n|1|2|\n|---|---:|\n|4|5|\n![Линия](measurements/dev1/probes.svg)'
        links,html=article(sample)
        parser=LinkCheck()
        parser.feed(html)
        self.assertEqual(links,['Раздел'])
        self.assertEqual((parser.tables,parser.charts),(1,1))
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):parser.validate(Path(tmp),{})
            parser.feed('<a id="top"></a>')
            parser.validate(Path(tmp),{'measurements/dev1/probes.svg':b''})

    def test_static_only(self):
        for example in ('<script>','<video>','<a onclick="f()">','<img src="https://example.org/a.png">'):
            with self.assertRaises(ValueError):LinkCheck().feed(example)


if __name__=='__main__':unittest.main()
