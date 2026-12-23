# 041 · Сбой файла в квитанции

По 040 можно судить по одному message или потребовать ещё exitCode от раннера. Выбираю второй вариант, чтобы не спутать Error('test failed') внутри теста с поломкой загрузчика.

Расширил _case и сверку итогов. python -B -m unittest discover -s tests -p test_receipts.py: 16 OK; аналогично test_suggest_signals.py: 2 OK. Не универсальный формат: эвристика зависит от тела репортёра Node 24, не проверяет происхождение отчёта.

Воспроизведение из корня: python -B - (stdin):

```python
from pathlib import Path
from continuum_next.suggestions import _summary
from subprocess import run
from tempfile import TemporaryDirectory
with TemporaryDirectory() as d:
    p = Path(d)/'case.cjs'
    for js in ['throw Error("boot")','require("node:test")("case",()=>{throw Error("test failed")})']:
        p.write_text(js)
        for fmt in ['junit']:
            r=run(['node','--test','--test-reporter='+fmt,str(p)],capture_output=True,encoding='utf8')
            from continuum_next.receipts import _junit
            xml=Path(d)/'case.xml'
            xml.write_text(r.stdout,encoding='utf8')
            print(r.returncode)
            try: print(_junit(xml,node=True))
            except ValueError as e: print(e)
```

Исправлено: При exit 1 процесс дал unavailable, настоящий Error с тем же message дал failed.
