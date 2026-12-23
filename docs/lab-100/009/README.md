# 009 · Сверка с независимой моделью отбора

**Состояние.** Ранний выход из 008 изменил расчёт остатка. Линейные цепочки не покрывают развилки, циклы альтернатив и повторное использование оснований.

**Варианты.** Сравнить время на одном большом графе или проверить новый расчёт против неподвижной точки на множестве малых графов.

**Выбор.** Сначала исключить изменение результата на границах бюджета и при общих основаниях.

**Ход и проверка.** Запуск из корня: `python -B -`, ввод:

```python
from random import Random
from continuum_next.context import _closure
rng = Random(58013)
checks = 0
for _ in range(500):
    keys = [str(i) for i in range(rng.randint(2, 22))]
    rows = {k: {"requires": [p for p in keys[:i] if rng.random() < .18]}
            for i, k in enumerate(keys)}
    alt = {k: set() for k in keys}
    for k in keys:
        p = rng.choice(keys)
        if k != p and rng.random() < .4:
            alt[k].add(p)
            alt[p].add(k)
    sizes = {k: rng.randint(1, 200) for k in keys}
    seen = set()
    for k in rng.sample(keys, len(keys)):
        if k in seen:
            continue
        required = {k}
        while True:
            expanded = required.union(*(alt[x] | set(rows[x]["requires"]) for x in required)) - seen
            if expanded == required:
                break
            required = expanded
        cost = sum(sizes[x] for x in required)
        for delta in (-1, 0, 1, 500):
            actual = _closure(k, rows, alt, seen, sizes, cost + delta)
            assert actual == (None if delta < 0 else (required, delta))
            checks += 1
        if rng.random() < .5:
            seen.update(required)
print(checks)
```

Скрипт на Python 3.13.9 напечатал `10104`. Алгоритм сравнения расширяет множество сразу во всех направлениях до стабилизации и лишь затем считает стоимость. Опыты моделируют положительные размеры строк, но не измеряют сериализатор и транспорт. Это проверка конечной выборки, не доказательство корректности на всех входах.

**Подтверждено.** 10 104 проверки групп и остатка совпали с расчётом через неподвижную точку.
