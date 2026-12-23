# 010 · Недоиспользованный бюджет компактного ответа

**Состояние.** В _fit_context не больше четырёх проб. После проверки целостности групп полезно измерить потерю вместимости.

**Варианты.** Подсчитать только байты либо сравнить реальный отбор с лучшим префиксом по числу утверждений.

**Выбор.** Использовать одинаковые по структуре независимые утверждения. Для каждой длины префикса точно проверить размер транспортного ответа.

**Ход и проверка.** Запуск из корня: `python -B -`, ввод:

```python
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
            out = s.context(**opts, fit_compact=True, max_bytes=b)
            actual = len(expand_context(out)["matches"][0]["claims"])
            assert size(out) == sizes[actual]
            print(safe, b, actual, max(i for i,v in enumerate(sizes) if v <= b), b-size(out))
```

Пары факт/лучший префикс по возрастанию бюджета: обычный ответ `26/27, 33/34, 44/47, 60/60, 60/60, 60/60`; for_use `19/20, 23/25, 35/35, 48/50, 60/60, 60/60`. Контроль размера совпал во всех точках. Набор намеренно однороден: не моделирует альтернативы и вытеснение карточек. Четыре попытки — ограниченный поиск, не обещание оптимума.

**Измерено.** В 6 из 12 ответов поместились бы ещё от 1 до 3 утверждений.
