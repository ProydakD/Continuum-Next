# 019 · Память аудита больших рабочих пространств

После копирования audit удерживает все задачи до вычисления heads. Альтернативы: потоково считать отпечаток либо собрать только идентификаторы и heads. Выбираю измерение второго способа: можно снизить пик без изменения канонического JSON.

Команда `python -` (сначала 3000 символов — ValueError, для опыта взят допустимый предел 2000):

```python
from pathlib import Path
from tempfile import TemporaryDirectory
import gc, tracemalloc
from continuum_next import Store
from continuum_next.store import _digest
with TemporaryDirectory() as d:
 a=Store(Path(d)/'db')
 for i in range(80):
    a.create_task(str(i),'b'*2000,'c'*2000)
 def compact():
    with a._tx() as c:
        assert c.execute("PRAGMA quick_check").fetchone()[0]=="ok"
        heads={}
        n=0
        for row in c.execute("SELECT DISTINCT task_id FROM events WHERE workspace=? ORDER BY task_id",("lab",)):
            task=a._read(c,row[0],"lab")[0]
            heads[task["id"]]=task["head"]
            n+=task["revision"]
        return dict(workspace='lab',events=n,tasks=len(heads),anchor=_digest(dict(workspace='lab',heads=heads)))
 expected=a.audit()
 for f in (a.audit,compact,compact,a.audit):
    gc.collect()
    tracemalloc.start()
    assert f()==expected
    print(f.__name__,tracemalloc.get_traced_memory()[1])
    tracemalloc.stop()
```

Вывод по порядку: 453758, 59352, 59352, 453758 байт. Это аллокации Python для 80 длинных задач, не RSS, не стоимость SQLite и не прогноз ускорения.

**Измерено.** Пик tracemalloc: 453758 байт против 59352 при равном результате аудита.
