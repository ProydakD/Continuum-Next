# 037 · История и проекция исхода в CLI

Сигнал 036 проверен на прямом вызове. Можно повторить пример без изменений или проверить историю, когда исход теряет силу лишь после предыдущей попытки. Выбираю второй вариант через CLI и локальную БД: сравнение с прошлым не должно подменить фактический список исходов.

Первый запуск остановился до CLI: Python-метод не принимает `keep=True` (`TypeError`), заменил на `release=False` по тестам проекта. Исправленная команда `python -B -`:

```python
import json, subprocess, sys
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import Store

def sample(name):
    return json.loads(Path(f'examples/{name}.json').read_text(encoding='utf-8'))

with TemporaryDirectory() as root:
    s = Store(Path(root)/'t.db', actor='planner')
    key = s.create_task('export','find','read')['id']
    s.claim_task(key, expected_revision=1)
    entries = sample('plan')
    plan = next(e for e in entries if e['id']=='compare')
    plan['hypotheses'].append('dedup')
    plan['outcomes'].append(dict(id='unique',excludes=['dedup']))
    s.checkpoint_task(key, 'plan', 'run', expected_revision=2, entries=entries, release=False)
    s.checkpoint_task(key, 'seen', 'run', expected_revision=3, entries=sample('plan-observation'))
    for rev in [3,4]:
        args = [sys.executable,'-B','-m','continuum_next','--db',str(s.path),'--json',
                'recommend',key,'--version','v1','--conditions','export-16','--at',str(rev),
                '--objective','one_probe','--max-seconds','30','--compare-history']
        result = json.loads(subprocess.check_output(args))
        print(rev,result['recommended'],result['warnings'],result['history_effect'])
        print(next(r for r in result['ranked'] if r['id']=='compare')['outcomes'])
```

Два процесса `recommend` завершились с кодом 0. На ревизии 3 выбор `trace`, предупреждений нет, `unique` исключает `dedup`. На ревизии 4 после попытки исключены `cache`, `dedup`, `writer`, для `unique` остаётся `[]`; выбор `compare`, предупреждение `no_guaranteed_reduction`, `choice_changed=true`. Это синтетический журнал, MCP не проверялся. `python -B -m unittest discover -s tests -p test_recheck_brief.py` — 15 OK; `git diff fda7cbb --check` без замечаний.

**Подтверждено.** При чтении ревизии 4 через CLI предупреждение указывает unique, а без истории победил бы trace.
