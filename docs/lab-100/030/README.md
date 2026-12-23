# 030 · Вместимость карточки после сбоя

В `brief` следующая рекомендация зависит от пропусков решений, но не явно от пропуска сбоев. Можно исследовать усечение UTF-8 или риск потерять запрет повтора при сохранённом предложении. Выбираю второй сценарий: он влияет на следующее действие читателя.

Прогон `python -B -` с восемью сбоями, сначала с `conditions="p"` и бюджетами 1024–2000: шаг увидел только при 1600 и 2000, оба раза без пропусков. Усиленный вариант с максимальными ID и коротким шагом:

```python
from tempfile import TemporaryDirectory
from pathlib import Path
from continuum_next import Store
from continuum_next.ledger import canonical
with TemporaryDirectory() as root:
    s = Store(Path(root) / 't.db')
    key = s.create_task('x', 'y', 'z', version='v')['id']
    s.claim_task(key, expected_revision=1)
    entries = [dict(kind='claim', id='a', text='a'),
               dict(kind='evidence', id='b', claim='a', stance='supports', source='x',
                    conditions='p', text='ok', sha256='a'*64)]
    for i in range(8):
        entries.append(dict(kind='attempt', id='r'*63+str(i), text='run', hypotheses=['a'],
                            version='v', conditions='p', status='failed', source='network',
                            result='down', retry_when='restored', seconds=1, cost=0))
    s.checkpoint_task(key, 'w', 'run', expected_revision=2, entries=entries)
    for budget in range(1065,1087):
        row = s.brief(key, max_bytes=budget)
        print(budget, len(canonical(row).encode()), row['omitted'], row['proposed'].get('next_step'))
```

При 1069–1083 решение уже видимо, но шаг ещё нет. С 1084 помещается ещё один сбой вместо решения. Гипотеза не подтверждена на этих карточках, не доказательство для будущих схем. Код не менял.

**Отклонено.** При сжатии карточки удалось скрыть пять сбоев, но не показать одновременно текст шага.
