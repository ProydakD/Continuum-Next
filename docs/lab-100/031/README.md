# 031 · Перенос сбоя между стендами

Карточка 030 без стенда оставляет `compare_conditions`. Возможны ещё пограничные случаи: оценка повторов с разными версиями или строгое основание с родителем на другом стенде. Выбираю последнее: `attempt_history` проверяет `usable` родителей, но без заданного стенда это не равносильно совпадению пары.

Временная БД, штатный пример экспорта, калибровка только на `other`. `python -B -`:

```python
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import Store
def sample(name):
    return json.loads(Path(f'examples/{name}.json').read_text(encoding='utf-8'))
with TemporaryDirectory() as d:
    s = Store(Path(d)/'journal.db', strict=True)
    key = s.create_task('x', 'y', 'z', version='v1')['id']
    s.claim_task(key, expected_revision=1)
    seen, = sample('plan-observation')
    proof = dict(kind='evidence', id='reading', claim='device', source=seen['source'],
                 text='15', stance='contradicts', project_version='v1', version='trace:1',
                 conditions=seen['conditions'])
    entries = sample('plan') + [
        dict(kind='claim', id='clock', text='calibrated'),
        dict(proof, id='pre', claim='clock', source='timer', stance='supports', conditions='other'),
        dict(kind='claim', id='device', text='16', requires=['clock']), proof,
        dict(seen, evidence_id='reading')]
    s.checkpoint_task(key, 'read', 'review', entries=entries, expected_revision=2)
    for bench in [seen['conditions'],None]:
        query = dict(task_id=key, version='v1', conditions=bench)
        print(bench, s.context(**query)['matches'][0]['attempts'])
        print('warn', 'review_attempt_source' in str(s.brief(**query)))
```

С `export-16` — `needs_revalidation`, `warn True`; без стенда — `compare_conditions`, `warn False`. В обоих случаях `context` возвращал пустые исключения. Это потеря сигнала в карточке, не доказательство ошибочного выбора плана.

**Подтверждено.** Без фильтра стенда строгая карточка теряет предупреждение об основании на другом стенде.
