# E · Повтор проверяемого плана, DSL `e/2`

В открытом опыте и отборе работал `e/1` (снимок `source.zip`). Он ошибочно
считал, что действующее измерение после конфликта всё ещё называется `read.A`.
В `e/2` принимается ровно один непустой ID, выданный доверенным адаптером:
привязка плана обязана совпасть с ним в обоих чтениях. Это не проверка
произвольного JSON на подлинность. Входом остаётся проверенный снимок.

Python 3.11+, стандартная библиотека. Проверки с адаптером M используют только
`TemporaryDirectory`. Из корня репозитория:

```powershell
python -B -m unittest -v experiments.continuum3_v3.e.test_executor
```

## Граница между выбором, проверкой и ответом

```python
import json
from experiments.continuum3_v3.e import execute, refund_plan

snapshot = graph.snapshot()  # Graph с seed(divisor=2), quantity_format="int"
target = {"quantity": 3, "price": 5}
plan = refund_plan(snapshot, ids=["A", "B", "C"], args=target)
saved = json.dumps(snapshot)
stats = {}
current = execute(plan, graph.snapshot, expected_args=target, stats=stats)
replay = execute(plan, lambda: json.loads(saved), expected_args=target)
assert current == replay and current["value"] == 9
```

1. Выбор задаёт участник. `refund_plan` копирует указанные ID и аргументы,
   версию DSL, checkout, версию проекта, окружение, значения и точные ссылки.
   Правильный порядок ролей: A (формат количества), B (делитель), C (возврат).
   D (формат отчёта) не заменяет A даже при совпадающем формате. Ни подбора
   другой записи, ни автозамены пропущенных аргументов нет.
2. `execute` проверяет выбор и при наличии `expected_args` сравнивает его с
   внешним **входом** задачи с учётом типов. Без него разрешён расчёт другого
   корректно типизированного запроса. Для цены 6 вместо 5 результат тоже 9;
   только численного сравнения недостаточно.
3. `read()` возвращает полный словарь снимка M. Для каждой используемой записи
   проверяются `action`, `rule_action` и `origin_action` (все `use`), отсутствие
   причин отказа, замкнутость зависимостей C → A, B, область и уникальность
   источника, значение и весь `ref`: task и rule с ID, revision и head,
   claim и evidence с ID и ревизиями. Неизменные A, B и C разрешают сдвиг
   общего anchor из-за постороннего события. Смена checkout, проекта, версии,
   среды или ссылки предка запрещает повтор даже при прежнем результате.
4. DSL вычисляет `integer(quantity) * round_half_up(price, divisor)` — **сначала
   цена единицы**, не сумма. Цена и количество неотрицательны, цена целая,
   A требует целого либо канонической десятичной строки. Никаких float.
5. Второе `read()` и такая же проверка **после** вычисления предшествуют
   принятию. `ANSWER` содержит `value`, `type`, `args` и `basis` — три записи
   `{id,scope,ref}`. При `RECHECK` нет значения или принятого основания:
   `value=type=None`, `basis=[]`, указаны `phase`, `reason`, `next_source`,
   `requested`. При отзыве A запрашивается A, а отдельно в `preserved` остаётся
   точная ссылка на проверенную B. Производную C повторно проверяют **после**
   восстановления источника. При сбое callback или недопустимой оболочке
   снимка `technical=True`; это не подтверждённый предметный отказ.

Адаптер M отвечает за достоверность проекции, включая сверку закреплённых
копий C с предками. E работает с её открытыми полями в `refund-lab / p1 /
prod`, не восстанавливает историю по JSON и не аутентифицирует файл. Фиксированный
JSON проверяет повтор, а не свежесть Store. Callback должен читать текущий
снимок заново. Между последней проверкой и внешним действием нет транзакции.
Сам исполнитель внешнего действия не выполняет.

## Выражения

```python
from experiments.continuum3_v3.e import evaluate

expr = ["round_half_up", ["mul", 5, ["arg", "n"]], 2]
assert evaluate(expr, {"n": 3}, {"n": "int"}) == 8
```

`evaluate(expr, args, types, *, stats=None)` возвращает ровно `int`, `bool` или
`str`, иначе выбрасывает `Recheck` с полями `reason` и `source`.
Литералы — только целые и булевы. `["arg", name]` читает именованный параметр;
ключи в `args` и `types` должны совпадать, не все обязаны использоваться.
Строка не исполняется и не преобразуется автоматически.

| Запись | Типы и правило |
| --- | --- |
| `[op, x, y]`, op = `add`, `sub`, `mul`, `max`, `gt` | Два целых, результат целое (для `gt` — bool) |
| `["round_half_up", x, d]` | Целые, d > 0, ближайшее целое, половины от нуля |
| `["eq", x, y]` | Только одинаковые типы, результат bool |
| `["and", x, y]`, `["not", x]` | Только bool, `and` вычисляет оба операнда |
| `["if", condition, x, y]` | Bool и две ветви одного типа; типы проверяются в обеих, вычисляется выбранная |
| `["format_int", x]`, `["parse_int", s]` | Неотрицательное целое ↔ десятичная строка ASCII без знака и ведущих нулей |

Не более 64 аргументов и 64 узлов снимка; имя до 128 байт UTF-8, строка
до 256 байт, модуль целого меньше 2²⁵⁶. Глубина AST до 32 (корень — 1),
до 1024 посещений, включая повторные вхождения поддерева, литералы и
невыбранные ветви. Циклы запрещены. Время внешнего чтения, размер исходного
потока JSON и ограничения процесса контролирует вызывающая сторона.

## Цена одного успешного повтора

Локальный прогон 2026-12-22, Python 3.13.9, Continuum Next 2.3.1,
база `e8ea2b9`, синтетический Graph, 12 тестов прошли. На каждый повтор
два чтения и пять посещений AST; компактный ответ — 1737 байт.

| Чтение | Повторов | read, мкс | bind, мкс | interpret, мкс | proof, мкс | Всего, мкс |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| JSON в памяти | 500 | 28,54 | 238,98 | 13,00 | 46,04 | 336,15 |
| Graph.snapshot | 3 | 146059,57 | 295,00 | 21,10 | 56,50 | 146453,60 |

Среднее, не гарантия задержки. `stats` накапливает наносекунды по этапам:
чтение, привязка плана с двумя проверками, интерпретация с типизацией,
сборка и копирование ответа с доказательствами без сериализации. Общее время
включает измерители и сравнение результатов. Выбор, создание плана и seed
не входят. Различие способов чтения не доказывает превосходства стратегии.

```powershell
@'
from json import loads
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from experiments.continuum3_v3.e import execute, refund_plan
from experiments.continuum3_v3.m.adapter import Graph, encode

with TemporaryDirectory() as root:
    graph = Graph(Path(root))
    graph.seed(divisor=2)
    raw = encode(graph.snapshot())
    plan = refund_plan(loads(raw), args={"quantity": 3, "price": 5})
    expected = execute(plan, lambda: loads(raw))
    assert expected["action"] == "ANSWER" and expected["value"] == 9
    print("answer bytes:", len(encode(expected).encode()))
    for label, read, n in [("JSON", lambda: loads(raw), 500), ("Store", graph.snapshot, 3)]:
        stats = {}
        t = perf_counter_ns()
        for i in range(n):
            result = execute(plan, read, stats=stats)
            assert result == expected
        stats["wall_ns"] = perf_counter_ns() - t
        print(label, n, {k: round(v/n, 1) for k, v in stats.items()})
'@ | python -B -
```
