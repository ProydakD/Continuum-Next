# 039 · Диагностика процесса Node

После 038 можно запретить любой fail или искать признаки сбоя процесса. Выбираю признаки в полной диагностике, чтобы не потерять обычное опровержение.

Уточнил _node_summary, добавил тест и описание. python -B -m unittest discover -s tests -p 'test_suggest*.py': 42 OK. Все четыре запуска дали код 1. При обрезке до счётчиков различение теряется; совпадающий пользовательский текст может лишить контрпримера.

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

```

Исправлено: В TAP и spec загрузка дала попытку, обычный сбой остался опровержением.
