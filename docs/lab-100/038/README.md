# 038 · Сбой загрузки Node

В TAP ненулевой fail обычно считается опровержением. Проверить исключение загрузчика или вложенные suite? Выбираю загрузчик: до теста код может не дойти вообще.

Node v24.15.0, Windows: проверил начало и конец вывода, все четыре процесса вернули 1, passed=False. У обоих TAP failureType=testCodeFailure, только у запуска файла есть exitCode. В spec есть отдельная строка 'test failed'. Итоговых счётчиков недостаточно для различения; запись в БД не проверял.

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
        for fmt in ['tap','spec']:
            r=run(['node','--test','--test-reporter='+fmt,str(p)],capture_output=True,encoding='utf8')
            print(fmt,r.returncode,_summary(r.stdout))
            print(r.stdout[-555:])
```

Подтверждено: Оба формата сочли ошибку до регистрации теста контрпримером.
