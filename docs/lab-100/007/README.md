# 007 · Цена невместимой группы

**Состояние.** Карточка выдаёт альтернативы совместно. Для каждой точки входа _closure заново обходит группу до сравнения с остатком бюджета.

**Варианты.** Замерить общее время или подсчитать обращение к вершинам при упаковке.

**Выбор.** Считать посещения в рабочей функции при разном размере группы. Это не зависит от нагрузки на машину.

**Ход и проверка.** Запуск из корня: `python -B -`, ввод:

```python
import importlib
from unittest.mock import patch
context = importlib.import_module("continuum_next.context")
original = context._closure
class CountingRows(dict):
    visits = 0
    def __getitem__(self, key):
        CountingRows.visits += 1
        return super().__getitem__(key)
def measured(key, rows, *args):
    return original(key, CountingRows(rows), *args)
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import Store
with TemporaryDirectory() as work:
    s = Store(Path(work) / "probe.db")
    for n in (16, 32, 64):
        key = s.create_task("tree", "sample", "check")["id"]
        s.claim_task(key, expected_revision=1)
        entries = [dict(kind="claim", id=f"c{i}", text="note",
                        alternatives=[f"c{i-1}"] if i else []) for i in range(n)]
        s.checkpoint_task(key, "next", "ok", expected_revision=2, entries=entries)
        CountingRows.visits = 0
        with patch.object(context, "_closure", measured):
            card = s.context(task_id=key, max_bytes=2048, limit=1)["matches"][0]
        print(n, CountingRows.visits, card["omitted_claims"])
```

Первая попытка: 96 записей превышали лимит 64 на событие (ValueError, код 1), а без limit=1 считались и соседние карточки. В исправленном опыте вывод `16 256 16`, `32 1024 32`, `64 4096 64`. Обходов ровно n², хотя первые несколько вершин уже не умещаются. Стоимость создания счётчика не включена в метрику. Следующий шаг — проверить ранний выход с сохранением отбора.

**Измерено.** На цепочке из 64 альтернатив упаковка обошла 4096 вершин, но не выдала ни одной.
