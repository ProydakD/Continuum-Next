# 003 · Слова как резервный поиск

**Состояние.** В 002 запрос camelCase не находит фразу из двух слов.

**Варианты.** Добавить независимые ключи слов или индексировать только соседние пары.

**Выбор.** Проверить дешевый первый вариант без записи индекса. Нужен рост попаданий без ложных ответов при пустой выдаче.

**Ход и проверка.** Запуск из корня: `python -B -`, ввод:

```python
from continuum_next.search import Query, _keys, _name_parts
for expanded in (False, True):
    true = false = 0
    for name in ("pixelWidth", "invoiceDate", "folderName", "userRole"):
        a, b = _name_parts(name)
        q = Query(name, None, True)
        if expanded:
            for w in (a, b):
                q.terms["word:" + w] = (w, 1)
        true += bool(q.score(_keys(a + " " + b))[2])
        for doc in (a, b, b + " before " + a):
            false += bool(q.score(_keys(doc))[2])
    print(expanded, true, false)
```

Вывод: `False 0 0`, `True 4 12`. Любой положительный вес делает совпадение кандидатом. Целевой смысл здесь — строгое имя из двух соседних частей в заданном порядке; для естественной речи оценка была бы другой. Прототип жил только в памяти процесса, индекс не менялся.

**Отклонено.** Разбиение camelCase на независимые слова добавило 4 попадания и 12 ложных совпадений.
