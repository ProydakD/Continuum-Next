# fix_tests: независимый отрицательный контроль 2.7.2

**Вердикт:** дефект воспроизведён на 2.7.1. Тесты переданы для интеграции, это не приёмка 2.7.2.

- Роль и видимый путь сеанса: `/root/fix_tests`; отдельный UUID не виден.
- Запрошено `gpt-6.3-astra`, `xhigh`. Видимые model/effort: `unknown` / `unknown`.
- 25.12.2026, 04:15:44–04:23:15 UTC (до фиксации отчёта). Windows, Python 3.13.9, MCP 2.3.0.
- Входы: `../../CN272-T5/{START.md,TEAM.md,FIX-2.7.2.md,tools/TESTS.md,tools/check_272.py}`,
  предоставленная координатором копия `tree/` из `c67462d` без artifacts и experiments.
  Проверен импорт 2.7.1; идентичность Git-архива не проверялась заново.
- Модификация дерева: только новые `tree/tests/test_272_history.py` и `tree/tests/test_272_interfaces.py`.
  Ядро, внешний тест, профили, Git и настройки не изменялись. Все БД одноразовые. Вызовов моделей не было.

## Наблюдения

1. До добавления тестов внешний `before` успешно воспроизвёл старые отказы: код 0, 14/14.
   Его же `after` на той же базе: код 1, старая версия и ровно семь расхождений:
   other_env, other_version, both_different, reverse_order, standalone_env, standalone_version, target_miss.
   Первое, other_env: вместо scan.b (2/3) рекомендация отсутствует, у trial3 причина
   conflicting_evidence, у trial4 — conditions_changed, обе строки used=false.
   В исходной задаче сохранён review_attempt_source. Сырые результаты: before (локально: `.work/t5/fix_tests/before.stdout.json`),
   after (локально: `.work/t5/fix_tests/after.stdout.json`), отдельно одноимённые `.stderr` и `.exit`.
2. Попарный эталон (локально: `.work/t5/fix_tests/tree/tests/test_272_history.py`) сверяет каждый целевой замер с каждым
   неотозванным фактом того же тезиса; не вызывает функции применения/голосования и не читает
   готовые оценки Ledger. Ledger используется для публикации входных данных.
   **248 историй, 124 расхождения**, на каждом знаке 62/124. Всюду у 2.7.1 причина
   conflicting_evidence. Первая разница `other_env/hit=True/0`: вместо read-b, counted,
   hit, (1, 1, 2/3) фактически нет выбора и оценки, try-main не использован.
   Эталон ожидает 160 решений ranked (включая исключённые голосования) и 88 блокировок.
   Все случаи, первое отличие и сырые результаты (локально: `.work/t5/fix_tests/pairwise.json`).
3. Новый набор на базе: 7 методов unittest, 132 неуспешные проверки с учётом subTest,
   0 ошибок запуска, 0 пропусков, 41.699 с, код 1. Включает те же 124 расхождения и восемь направленных:
   две проверки связи исхода с доказательством, граница локального/исторического контекста,
   приоритет конфликта источника, прямая локальная проверка и три цели интерфейсов.
   См. stderr (локально: `.work/t5/fix_tests/unit.stderr`), stdout (локально: `.work/t5/fix_tests/unit.stdout`), код (локально: `.work/t5/fix_tests/unit.exit`).
4. Интерфейсные тесты (локально: `.work/t5/fix_tests/tree/tests/test_272_interfaces.py`) сверяют полный ответ Store, CLI JSON и реального
   MCP stdio на страницах до 24 576 байт, включая снимки, оценки, ID и compare_history.
   На 2.7.1 три интерфейса совпали на всех целях, но вернули отказ вместо выбора. Смена карты,
   лимита, watch или только донора отклонила старый курсор. Чтения и отказ строгой сдачи
   не изменили логический дамп SQLite. Отдельно проверен контроль на 2.7.1 после явного
   отзыва противоположного **факта**: появился direct_observation_required, 2/3, после
   местного измерения — already_confirmed. Старая ревизия, истекшая аренда и смена источника
   между выбором и сдачей дали отказы; после восстановления источника — verified.
   Это контроль работоспособности фикстуры, не результат на 2.7.2.

## Повтор (из каталога этого отчёта)

~~~powershell
$kit = (Resolve-Path ../../CN272-T5).Path
$base = (Resolve-Path tree).Path
$python = (Resolve-Path ../env/Scripts/python.exe).Path
python -I -S -B -X utf8 "$kit/tools/check_272.py" --repo "$base" --stage before
python -I -S -B -X utf8 "$kit/tools/check_272.py" --repo "$base" --stage after
Push-Location $base
& $python -B -X utf8 -m unittest discover -s tests -p 'test_272*.py' -v
@'
import sys, json
sys.path.insert(0, "tests")
from test_272_history import comparisons
cases = list(comparisons())
diff = [row for row in cases if row[1] != row[2]]
print(json.dumps(dict(total=len(cases), mismatches=len(diff), first=diff[:1])))
'@ | & $python -B -X utf8 -
Pop-Location
~~~

Для нового кандидата заменить `$base` на корень с интегрированными тестами,
выполнить `after`, unittest и пересчёт. Ожидание: коды 0, ноль расхождений и пропусков.

## SHA-256

| Файл | SHA-256 |
|---|---|
| tree/continuum_next/planning_history.py | d3fd39c66ffecd84829b8eccdcb853a36c6c6360e20aa5340b19bb5c1b616ede |
| tree/tests/test_272_history.py | 590ce2e36cad9985d7bef5151e497d53570b4bacf575f16abc3d688af9f6155e |
| tree/tests/test_272_interfaces.py | fe96eabb11f70e56a0ea42bc272f2de833ff84cdcc0c2309a60ad7eec41db3b4 |
| pairwise.json | 5f1f49b70d076c98f94ca909ae72351ca2350e2fdbdd4cb718ab282e39793727 |

## Границы проверки

Эталон ограничен малыми однознаковыми целевыми замерами одного метода, сравнивает
попарно основания основного голоса, а не все метаданные ответа. Конфликты нескольких
методов/задач и интерфейсы проверены отдельными направленными тестами. Проверки
на кандидате, общий suite, сборка, производительность, регрессии, пилоты и откат — вне роли.
