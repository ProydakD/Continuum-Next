# 069 · Не считать срыв beforeEach опровержением теста

Ветка `next100/069` · начало `388c7bc7cc99`.

## Что есть перед опытом

039 сохранил fail при соседнем пропуске, но Node включает в fail и hookFailed: если перед тестом не подготовился стенд, тело может вообще не выполниться.

## Выбор

**Проверяю:** Проверить реальные TAP, spec и JUnit для срывов beforeEach, afterEach и настоящего сбоя; учитывать различимость причины в каждом формате.

Другие варианты:
- Любое fail=1 считать опровержением.
- Отбрасывать вообще все неполные отчёты.

Честнее сохранить попытку с затратами или unavailable, если источник не позволяет подтвердить сбой самого теста.

## Ход работы

Снял три вида вывода у четырёх программ: TAP содержит hookFailed, spec — кадр TestHook.run, XML — тип сбоя. Раньше это вело к contested даже без тела теста. Теперь текст с явным признаком хука остаётся попыткой, в структурированном профиле отдельно суммируются проблемы окружения и реальные падения. Проверены и XML с обоими исходами, и сохранение попыток без evidence. Повторены 17 программ Node.

## Проверка

- `python -B -X utf8 -m unittest discover -s tests -p test_suggestions.py -k hook_diagnostics -v` → код 1 · 1 тестов.
- `python -B -X utf8 -m unittest discover -s tests -p test_receipts.py -k separates_setup -v` → код 1 · 1 тестов.
- `python -B -X utf8 -m unittest discover -s tests -p test_suggestions.py -k hook -v` → код 0 · 2 тестов.
- `python -B -X utf8 -m unittest discover -s tests -p test_receipts.py -k separates_setup -v` → код 0 · 1 тестов.
- `python -B -X utf8 -m experiments.node_receipts` → код 0.

**Исправлено:** Реальные beforeEach и afterEach: TAP/spec → attempt, профиль Node JUnit → unavailable; обычное падение с skip осталось контрпримером.

В текстах смешанный отчёт с хуком разбираю консервативно как попытку. Усечённая сводка без диагностик не позволяет отличить сбой хука; лучше передавать полный проверяемый профиль JUnit.
