# 048 · Потеря цифр до сравнения

В 047 представление числа оказалось значимым. Проверить дроби на границе точности или запись отрицательного нуля? Выбираю точность: возможен ложный результат вместо безопасного отказа.

Проверил байты входного отчёта, а не уже разобранный список Python. Контроль 1.0 дал observation. Для 1e-400 при этом пороге результат не различим. Указанная потеря точности относится к сравнению исходных десятичных чисел, не ошибке операции float. Не публиковал.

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
    for value in ['1.0','1.0000000000000001','1.0000000000000002','1e-400']:
        raw=('[{"check":"sample","source":"ci:sample","conditions":"lab","actual":'+value+',"expected":1,"op":"<="}]').encode()
        v=suggest(store,key,raw)
        print(value,[c['type'] for c in v['candidates']],v['skipped'])
```

Подтверждено: JSON 1.0000000000000001 <= 1 предложен как observation, соседнее 1.0000000000000002 — как counterexample.
