# 033 · Цена чередования версий

В 032 сохранена только последняя оценка. Можно измерить полное время SQLite или посчитать вызовы оценки на равных входах в разном порядке. Выбираю счётчик: меньше шума, виден риск повторного обхода графа.

Команда `python -B -`, синтетический срез полей для `attempt_history` (не запись в журнал):

```python
from unittest.mock import patch
from continuum_next import applicability, planning
claims = [dict(id=k, state="supported", requires=[] if k=="clock" else ["clock"])
          for k in ("clock","sensor")]
evidence = [dict(id=k+v, claim=k, project_version=v, version="1", source=k,
                 conditions="prod", withdrawal=None, stance="supports")
            for k in ("clock","sensor") for v in "AB"]
for versions in ("A"*40+"B"*40, "AB"*40):
    attempts = [dict(id=str(i), evidence_id="sensor"+v, conditions="prod", version=v,
                     status="failed", text="read", hypotheses=["sensor"], source="sensor")
                for i,v in enumerate(versions)]
    packet = dict(task={}, claims=claims, evidence=evidence, attempts=attempts)
    with patch.object(applicability, "evaluate", wraps=applicability.evaluate) as count:
        rows, _, alerts = planning.attempt_history(packet, {}, None, None, strict=True)
        print(count.call_count, len(rows), len(alerts))
```

Получены `2 80 0` и `80 80 0`. Обе обработки сохранили все 80 строк без предупреждений. Это число вызовов, не отношение времени ответа.

**Измерено.** Чередование двух версий дало 80 оценок вместо 2 при неизменном количестве записей.
