# 006 · Совпадение источников после нормализации

**Состояние.** В 005 сохранено исходное написание для точного поиска. Одних тестов по заголовкам недостаточно.

**Варианты.** Сравнить внутренние баллы или порядок карточек до и после переиндексации.

**Выбор.** Проверить первое место настоящей записи с разными адресами и более свежим одноимённым заголовком.

**Ход и проверка.** Запуск из корня: `python -B -`, ввод:

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import Store
with TemporaryDirectory() as work:
    s = Store(Path(work) / "probe.db")
    addresses = ["price  delta", "price delta", "price\tdelta", "price\u00a0delta"]
    for a in addresses:
        key = s.create_task(repr(a), "probe", "next")["id"]
        s.claim_task(key, expected_revision=1)
        s.finish_task(key, "ok", expected_revision=2, entries=[
            dict(kind="claim", id="c", text="value"),
            dict(kind="evidence", id="e", text="yes", stance="supports", claim="c", source=a)])
    s.create_task("priceDelta", "probe", "next")
    for stage in range(2):
        if stage:
            s.rebuild_index()
        for a in addresses:
            opts = dict(semantic=True, limit=1)
            found = s.context(a, **opts)
            assert found == s.context(a, full_scan=True, **opts)
            assert found["matches"][0]["title"] == repr(a)
        print(stage, len(addresses))
```

Вывод: `0 4`, `1 4`. Четыре адреса на одном журнале, повтор после reindex. Отличие только во внутренних разделителях, не по краям строки: require_text обрезает края. Гарантию на произвольные ранги, версии или модель это не даёт.

**Подтверждено.** 8 из 8 адресов заняли первое место; полное чтение и индекс совпали.
