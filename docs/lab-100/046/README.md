# 046 · Привязка срыва к числовому критерию

В 045 цель новая. Для существующей цели проверить повтор попытки или коллизию с одноимённым замером? Выбираю коллизию: прежняя цель может иметь другой смысл.

Принял замер в синтетической базе, проверил два новых предпросмотра: attempt с auto_blocked=generated_target и отказ changed_criterion. Это прогноз, не запись этих двух сигналов. Оснований запрещать привязку любой попытки к числовой цели не нашёл.

Воспроизведение из корня: python -B - (stdin):

```python
from continuum_next import Store
from continuum_next.suggestions import suggest,save_suggestions
from pathlib import Path
from tempfile import TemporaryDirectory
with TemporaryDirectory() as d:
    store=Store(Path(d)/'db',actor='qa')
    key=store.create_task('case','verify','run',version='v1')['id']
    store.claim_task(key,expected_revision=1)
    row=dict(check='sample',conditions='lab',source='ci:sample',project_version='v1')
    rows=[dict(row,actual=7,op='<=',expected=10)]
    view=suggest(store,key,rows)

    saved=save_suggestions(store,key,rows,expected_revision=2,result='review',next_step='retry',release=False,accept=view['digest'])
    for extra in [dict(blocked='fixture',seconds=1,cost=0),dict(output='Ran 1 test in 1.0s\nOK')]:
        v=suggest(store,key,[dict(row,**extra)])
        print(v['candidates'],v['skipped'])
```

Подтверждено: Срыв не изменил прогноз supported, успешный тест не заменил числовой критерий.
