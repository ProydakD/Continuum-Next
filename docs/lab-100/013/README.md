# 013 · Сквозная выдача с изменяемым бюджетом страниц

**Состояние.** Оставлены изменения 005 и 008; прогноз 011 отклонён. Отдельные опыты не проверяют совместную работу пагинации, семантики и компактного формата.

**Варианты.** Запустить известную панель или составить новый набор из более чем 20 карточек с разными связями и малым бюджетом.

**Выбор.** Пройти все страницы дважды с перестройкой индекса; сопоставить с полным чтением и фиксированным множеством ID, проверить целостность групп и скрытие текста.

**Ход и проверка.** Запуск из корня: `python -B -`, ввод:

```python
from continuum_next.compact import expand_context
from continuum_next.ledger import canonical
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import Store
with TemporaryDirectory() as work:
    s = Store(Path(work) / "probe.db")
    targets = set()
    for i in range(23):
        key = s.create_task("postalRegion", "example", "next")["id"]
        targets.add(key)
        s.claim_task(key, expected_revision=1)
        entries = [dict(kind="claim", id=f"z{j}", text="privateNote",
                        alternatives=[f"z{j-1}"] if j else []) for j in range(1+i%9)]
        s.checkpoint_task(key, "next", "ok", expected_revision=2, entries=entries)
    s.create_task("postalRegionExtra", "example", "next")
    s.create_task("postalRegion", "example", "next", workspace="foreign")
    for stage in range(2):
        if stage:
            s.rebuild_index()
        seen, page, steps = set(), "first", 0
        while page:
            b = (2048, 3200, 6200)[steps%3]
            opts = dict(semantic=True, max_bytes=b, fit_compact=True, for_use=True, page=page)
            out = s.context("postal\t  region", **opts)
            assert out == s.context("postal\t  region", full_scan=True, **opts)
            assert len(canonical(out).encode()) <= b and "privateNote" not in canonical(out)
            for card in expand_context(out)["matches"]:
                assert not card["claims"] or not card["omitted_claims"]
                assert card["task_id"] not in seen
                seen.add(card["task_id"])
            steps += 1
            assert steps <= 23
            page = out["next_page"]
        assert seen == targets
        print(stage, steps, len(seen))
```

Вывод `0 6 23`, `1 6 23`. Все 12 страниц совпали с full_scan и уложились в лимит; текст неподтверждённых записей скрыт. Проверка не требует наличия каждого вывода: группу можно опустить целиком. Испытана синтетическая база без модели и одновременных записей.

**Подтверждено.** Оба обхода вернули 23 задачи на 6 страницах без дублей и разрыва групп.
