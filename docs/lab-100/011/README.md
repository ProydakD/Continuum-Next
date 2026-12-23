# 011 · Прогноз следующей попытки по фактическому размеру

**Состояние.** В 010 четыре попытки недобрали 10 утверждений в сумме по бюджетам и режимам.

**Варианты.** Добавить пятую пробу или использовать измеренную степень сжатия для выбора следующего бюджета.

**Выбор.** Оставить четыре пробы и сравнить пропорциональную оценку с делением интервала пополам. При выходе за границы сохранить старое деление.

**Ход и проверка.** Запуск из корня: `python -B -`, ввод:

```python
import importlib
from unittest.mock import patch
ctx = importlib.import_module("continuum_next.context")
def proportional(render, budget, candidates):
    first = render(budget)
    best = compact_context(first)
    kept = ctx._included(first)
    low, high = budget, min(4*budget, 262144)
    trial = min(2*budget, high)
    for _ in range(4):
        if trial <= low:
            break
        native = render(trial)
        compact = compact_context(native)
        used = size(compact)
        if used > budget:
            high = trial - 1
        else:
            low = trial
            included = ctx._included(native)
            if included > kept:
                best, kept = compact, included
            if len(native["matches"]) == candidates and not any(c["truncated"] for c in native["matches"]):
                break
        estimate = trial * budget // used
        trial = estimate if low < estimate <= high else (low + high + 1) // 2
    return best
from continuum_next.compact import compact_context, expand_context
from continuum_next.ledger import canonical
def size(x):
    return len(canonical(x).encode())
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import Store
with TemporaryDirectory() as work:
    s = Store(Path(work) / "probe.db")
    key = s.create_task("archive", "example", "next")["id"]
    s.claim_task(key, expected_revision=1)
    entries = [dict(kind="claim", id=f"c{i:02}", text="note") for i in range(60)]
    s.checkpoint_task(key, "next", "ok", expected_revision=2, entries=entries)
    for safe in (False, True):
        opts = dict(task_id=key, limit=1, for_use=safe)
        full = s.context(**opts)
        card = full["matches"][0]
        sizes = []
        for n in range(61):
            part = dict(card, claims=card["claims"][:n], omitted_claims=60-n, truncated=n<60)
            sizes.append(size(compact_context(dict(full, matches=[part], truncated=n<60))))
        for b in (2048, 2400, 3072, 4096, 6144, 8192):
            with patch.object(ctx, '_fit_context', proportional):
                out = s.context(**opts, fit_compact=True, max_bytes=b)
            actual = len(expand_context(out)["matches"][0]["claims"])
            assert size(out) == sizes[actual]
            print(safe, b, actual, max(i for i,v in enumerate(sizes) if v <= b), b-size(out))
```

Прототип заменял функцию только в памяти тестового процесса. В порядке бюджетов обычный режим дал `27, 34, 47, 60, 60, 60`; for_use — `20, 25, 35, 50, 60, 60`. Достигнут лучший префикс 12/12. Для простоты прототип не имеет раннего возврата при изначально полной карточке, но лимит в четыре дополнительные попытки сохранён. До выводов о переносимости нужен другой тип содержимого.

**Измерено.** На однородной серии пропорциональная оценка закрыла все 10 пропусков.
