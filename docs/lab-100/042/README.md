# 042 · Смешанная проверка Node

После 041 ошибки окружения отделены от failures. Сопоставить смеси ошибок с провалом условия или исследовать время исполнения? Сначала смесь: нельзя потерять наблюдаемый провал.

Все коды 1. Не вычитаю число диагностических строк из fail: это не уникальные идентификаторы тестов. При смешанных сбоях предпочтительна квитанция JUnit или раздельные запуски. Один локальный пример.

Воспроизведение из корня: python -B - (stdin):

```python
from pathlib import Path
from continuum_next.suggestions import _summary
from continuum_next.receipts import _junit
from subprocess import run
from tempfile import TemporaryDirectory
with TemporaryDirectory() as d:
    a,b=Path(d)/'a.cjs',Path(d)/'b.cjs'
    a.write_text('throw Error("boot")')
    b.write_text('require("node:test")("case",()=>{throw Error("check")})')
    for fmt in ['tap','spec','junit']:
        r=run(['node','--test','--test-reporter='+fmt,str(a),str(b)],capture_output=True,encoding='utf8')
        if fmt == 'junit':
            xml=Path(d)/'case.xml'
            xml.write_text(r.stdout,encoding='utf8')
            print(fmt,r.returncode,_junit(xml,node=True))
        else:
            print(fmt,r.returncode,_summary(r.stdout))
```

Ограничение: В смешанном запуске JUnit сохранил errors=1, failures=1; TAP и spec дали попытку.
