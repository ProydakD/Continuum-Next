# 012 · Переносимость прогноза на разреженные записи

**Состояние.** Прототип 011 выиграл на коротких строках равной длины. В настоящих карточках есть длинный текст и не у каждого вывода есть наблюдение.

**Варианты.** Проверить ещё один однородный набор или сменить и данные, и бюджеты, сравнивая включение множеств ID.

**Выбор.** Заранее отклонить замену при потере хотя бы одного ранее выдаваемого ID; рост счётчика не заменяет сохранение содержимого.

**Ход и проверка.** Использовал из [011](../011/README.md) начало Python-скрипта до (не включая) `from pathlib import Path`, далее заменил тестовый набор следующим блоком. Запуск `python -B -` из корня:

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import Store
with TemporaryDirectory() as work:
    s = Store(Path(work) / "probe.db")
    key = s.create_task("compass", "references", "stage")["id"]
    s.claim_task(key, expected_revision=1)
    entries = []
    for i in range(40):
        cid = f"z{i:02}"
        entries.append(dict(kind="claim", id=cid, text="ярлык "*(1+(i*19)%37)))
        if i%2:
            entries.append(dict(kind="evidence", id="e"+cid, source="log/"+cid,
                                claim=cid, stance="supports", text="valid "*((i*3)%29+1)))
    s.checkpoint_task(key, "next", "ok", expected_revision=2, entries=entries)
    for safe in (False, True):
        tally = dict(more=0, equal=0, less=0, changed=0)
        for b in range(2111, 15000, 373):
            opts = dict(task_id=key, limit=1, for_use=safe, max_bytes=b, fit_compact=True)
            def ids(out):
                assert size(out) <= b
                return {c["id"] for c in expand_context(out)["matches"][0]["claims"]}
            base = ids(s.context(**opts))
            with patch.object(ctx, "_fit_context", proportional):
                variant = ids(s.context(**opts))
            k = "more" if variant > base else "less" if variant < base else "equal" if variant == base else "changed"
            tally[k] += 1
        print(safe, tally)
```

Обычный режим: `more=12, equal=4, less=13, changed=6`; for_use: `more=2, equal=27, less=6, changed=0`. Строгое подмножество в 19 точках и несравнимые наборы в 6. Ограничение размера соблюдалось; замена метода всё же не прошла критерий. Код продукта не менялся. Этот вывод об одном прототипе, не о любых методах интерполяции.

**Отклонено.** В 25 из 70 сравнений потерян хотя бы один ранее выдаваемый ID.
