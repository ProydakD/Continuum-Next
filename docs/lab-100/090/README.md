# 090 · Цена сравнения соседних ревизий

**Состояние.** В 089 один вызов task_diff восстанавливает два префикса, а следующая страница повторяет это чтение. В больших задачах префиксы почти совпадают.

**Варианты.** Сохранить кэш между клиентами; снимать левую проекцию во время восстановления правой; замерить вклад повторного разбора отдельно от прикладных проверок.

**Выбор.** Посчитать фактические декодирования в обычной задаче и проверить вариант с одним проходом. Не менять путь восстановления старых правил ради эксперимента.

**Ход и проверка.** На Python 3.13, Windows: 80 событий, из них 78 пар claim/evidence. Вызов `Store._decode` подсчитан инструментированием; медиана 15 локальных запусков без прогрева не является SLA. До правки для 1, 40, 79 и 80 → 80: 81/120/159/80 декодирований, 14,80/19,66/23,61/14,45 мс. Теперь обычная задача сохраняет сводку и продолжает ту же цепочку в одной транзакции: 80/80/80/80 и 15,99/16,71/15,59/14,99 мс. Правила остаются на двух полных чтениях из-за унаследованных оснований. `PYTHONPATH=tests python -m unittest test_task_diff test_history_file test_rules` — 19/19, в том числе сверены 28 пар границ экспорта с независимыми префиксами.

Воспроизведение: `python -` в корне с таким вводом:

```python
from continuum_next import Store
from pathlib import Path
import tempfile
from time import perf_counter
from statistics import median

class CountStore(Store):
    reads = 0

    def _decode(self, row):
        self.reads += 1
        return Store._decode(row)

with tempfile.TemporaryDirectory() as work:
    s = CountStore(Path(work) / "db", actor="worker")
    t = s.create_task("test", "measure", "go")["id"]
    s.claim_task(t, expected_revision=1)
    for i in range(2, 80):
        s.checkpoint_task(t, "more", str(i), expected_revision=i, release=False, entries=[
            dict(kind="claim", id=f"c{i}", text="claim"),
            dict(kind="evidence", id=f"e{i}", text="proof", claim=f"c{i}", stance="supports", source=f"s{i}")])
    for start in [1, 40, 79, 80]:
        ms = []
        for _ in range(15):
            s.reads = 0
            before = perf_counter()
            diff = s.task_diff(t, from_revision=start, to_revision=80)
            ms.append((perf_counter() - before) * 1000)
        print(start, s.reads, round(median(ms), 2), len(diff["claims"]), len(diff["evidence"]))
```

**Результат: Принято.** Для 79 → 80 убраны 79 повторных декодирований. На 1 → 80 ускорение не доказано. Новых постоянных кэшей нет; новая страница снова проверяет историю.
