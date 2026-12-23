# 049 · Проверка точности входного JSON

По 048 можно сменить числовую модель всех записей или отказать при потере десятичного значения на входе. Выбираю отказ: без миграции идентификаторов и без публикации округлённого основания. Проверить обычные десятичные числа и крайние экспоненты.

Добавил проверку при parse_float, описание и тесты. python -B -m unittest discover -s tests -p 'test_suggest*.py': 45 OK. Новый отказ затрагивает весь входной отчёт, включая поля цены; не требует изменения формата уже записанных ID. Не заменяет арифметику float на Decimal и не восстанавливает точность, утраченную до передачи в библиотеку. Прежние ручные тексты критериев этим фильтром не проверяются.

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
    for value in ['1.0','1.0000000000000001','1.0000000000000002','1e-400','0.1','1.00','1e9999999999999999999999']:
        raw=('[{"check":"sample","source":"ci:sample","conditions":"lab","actual":'+value+',"expected":1,"op":"<="}]').encode()
        try: v=suggest(store,key,raw)
        except ValueError as exc:
            print(value,exc); continue
        print(value,[c['type'] for c in v['candidates']],v['skipped'])
```

Исправлено: Три входа с потерей точности отклонены; 0.1 и 1.00 сохранены для сравнения, соседний порог дал контрпример.
