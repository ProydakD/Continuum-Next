# 047 · Численно равные пороги

В 046 важна точная идентичность критерия. Проверить представления 10 и 10.0 или границу по условиям? Выбираю JSON-типы: разные экспортёры могут сериализовать одно значение по-разному.

На временной базе проверил три варианта. Не менял существующие ID и каноническую сериализацию: сопоставление разных форм меняет договорённость для уже записанных целей. При экспорте фиксировать форму числа. Не проверял ручные цели.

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
    for value in [10,10.0,10.00001]:
        v=suggest(store,key,[dict(row,actual=8,op='<=',expected=value)])
        print(value,[c['type'] for c in v['candidates']],v['skipped'])
```

Ограничение: После <= 10 новый замер при 10 принят на просмотр, 10.0 и 10.00001 — changed_criterion.
