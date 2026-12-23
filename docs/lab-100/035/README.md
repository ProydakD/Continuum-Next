# 035 · Проверка с неопределённым исходом

Выбор `one_probe` минимизирует худший остаток, но при равенстве использует `score`. Можно оценить влияние цены или неопределённого исхода. Выбираю неопределённость: важно понять, различает ли интерфейс лучший доступный план и гарантированное сужение поиска.

В пример экспорта добавил вариант отсутствия сигнала. Ввод для `python -B -`:

```python
from pathlib import Path
import json
from continuum_next.planning import recommend
entries = json.loads(Path("examples/plan.json").read_text(encoding="utf-8"))
claims = [dict(c,state="proposed") for c in entries if c["kind"]=="claim"]
plans = [p for p in entries if p["kind"]=="experiment"]
plans[0]["outcomes"].append(dict(id="no_signal", excludes=[]))
packet = dict(task=dict(id="task", revision=3, head="a"*64), claims=claims, experiments=plans)
for seconds in [9,10,30,120]:
    result = recommend(packet, version="v1", conditions="export-16", max_seconds=seconds,
                       objective="one_probe")
    print(seconds, result["recommended"], [r["worst_remaining"] for r in result["ranked"]],
          result["warnings"])
```

При 9 с плана нет; при 10, 30 и 120 с выбраны `trace`, `compare`, `replay` с худшими остатками 5, 4 и 1. Все списки предупреждений пусты. Ранжирование соответствует контракту, но нулевую гарантию приходится вычислять самостоятельно.

**Ограничение.** При бюджете 10 секунд выбран trace, худший остаток равен исходным пяти гипотезам, предупреждений нет.
