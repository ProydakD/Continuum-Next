# 040 · Идентичность сбоев в Node JUnit

В 039 текстовые форматы дают маркеры. Для JUnit проверить аналог или разбирать пропуски? Выбираю проверку аналога до переноса эвристики.

Одинаковые счётчики failures=1, errors=0 при exit 1. У файла в отличие от контроля message=test failed и в теле есть exitCode: 1. Проверен только локальный Node 24.15, без публикации.

Воспроизведение из корня: python -B - (stdin):

```python
from pathlib import Path
from continuum_next.suggestions import _summary
from subprocess import run
from tempfile import TemporaryDirectory
with TemporaryDirectory() as d:
    p = Path(d)/'case.cjs'
    for js in ['throw Error("boot")','require("node:test")("case",()=>{throw Error("check")})']:
        p.write_text(js)
        for fmt in ['junit']:
            r=run(['node','--test','--test-reporter='+fmt,str(p)],capture_output=True,encoding='utf8')
            from continuum_next.receipts import _junit
            xml=Path(d)/'case.xml'
            xml.write_text(r.stdout,encoding='utf8')
            print(r.returncode, r.stdout[:500])
            try: print(_junit(xml,node=True))
            except ValueError as e: print(e)
```

Опровергнуто: Одного failure type=testCodeFailure недостаточно: оба XML дали failed.
