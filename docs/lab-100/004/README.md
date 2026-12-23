# 004 · Вставка имён из таблиц

**Состояние.** Разбиение на независимые слова оказалось шумным. Цельное имя через один пробел уже ищется семантически.

**Варианты.** Нормализовать пробельные разделители только при расширении имён либо преобразовывать исходный запрос целиком.

**Выбор.** Проверить вклад разделителя через публичный API до любых изменений. Двойной пробел может быть частью адреса источника.

**Ход и проверка.** Запуск из корня: `python -B -`, ввод:

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import Store
with TemporaryDirectory() as work:
    s = Store(Path(work) / "probe.db")
    s.create_task("marketPrice", "widget", "next")
    s.create_task("marketPriceExtra", "widget", "next")
    for sep in (" ", "  ", "\t", "\n", "\u00a0"):
        q = "market" + sep + "price"
        try:
            a = s.context(q, semantic=True)
            assert a == s.context(q, semantic=True, full_scan=True)
            print(repr(sep), [m["title"] for m in a["matches"]])
        except ValueError as ex:
            print(repr(sep), str(ex))
```

Индекс и полное чтение совпали для всех пяти запросов, длинная форма не попала ни разу. Между строками может быть граница разных понятий. Для дальнейшей пробы оставляю горизонтальные разделители: пробелы, табуляцию и неразрывный пробел.

**Подтверждено.** Обычный пробел нашёл marketPrice, 4 иных разделителя дали пустую выдачу.
