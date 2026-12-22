# 096 · Проверить сборку и поведение установленного wheel вне рабочей копии

Ветка `next100/096` · начало `ac3c8da6ffb1`.

## Что есть перед опытом

В пакете стало 38 модулей. Тесты из checkout не доказывают включение новых файлов и работу отдельного клиента через CLI и stdio.

## Выбор

**Проверяю:** Собрать два wheel с фиксированным временем из разных чистых каталогов, установить один в отдельный venv. Сверить файлы и поведение клиента с изолированной рабочей папкой.

Другие варианты:
- Запускать CLI из корня без установки.
- Переписать установленный пользовательский клиент ради проверки.

Нужна фактическая поставка без импорта исходников из cwd. Настоящие профили, настройки MCP, dist и опубликованные версии остаются нетронутыми.

## Ход работы

Собрал с `SOURCE_DATE_EPOCH=1797966106` из двух независимых распаковок упаковочных входов ac3c8da на CPython 3.13.9, setuptools 78.1.0, wheel 0.45.1. SHA-256 `ce2e5dc75ee95b101cd9bccad136138ffd35064d21ebb5e91faaceec00c0aa4f`. Автономному uv не хватило pydantic-core в кэше. Поставил wheel с MCP 2.3.0 и pydantic 2.13.4 из готовых пакетов через pip только в новом venv; pip check прошёл. Изолированным `python -I` сравнил модули, метаданные, CLI, создание и освобождение задачи, закреплённый JSONL, staged и аудит. Отдельный сценарий worktree дал восемь событий и рабочее разделение областей.

## Проверка

- `python -B -X utf8 -m pip wheel --disable-pip-version-check --no-index --no-build-isolation --no-deps --wheel-dir $OUT\package-24\one\dist .` → код 0.
- `python -B -X utf8 -m pip wheel --disable-pip-version-check --no-index --no-build-isolation --no-deps --wheel-dir $OUT\package-24\two\dist .` → код 0.
- `uv venv --offline --no-project --python python $OUT\package-24\venv` → код 0.
- `uv pip install --offline --python $OUT\package-24\venv\Scripts\python.exe continuum-next[mcp] @ file:///$OUT/package-24/two/dist/continuum_next-2.4.0-py3-none-any.whl` → код 1.
- `python -B -X utf8 -m pip --python $OUT\package-24\venv\Scripts\python.exe install --disable-pip-version-check --no-input --only-binary=:all: --quiet --retries 1 --timeout 20 $OUT\package-24\two\dist\continuum_next-2.4.0-py3-none-any.whl[mcp] pydantic==2.13.4` → код 0.
- `python -B -X utf8 -m pip --python $OUT\package-24\venv\Scripts\python.exe check --disable-pip-version-check` → код 0.
- `$OUT\package-24\venv\Scripts\continuum-next.exe --version` → код 0.
- `$OUT\package-24\venv\Scripts\python.exe -I -B -X utf8 $REPO\tools\check_wheel_24.py $OUT\package-24\two\dist\continuum_next-2.4.0-py3-none-any.whl` → код 0.
- `$OUT\package-24\venv\Scripts\python.exe -I -B -X utf8 $REPO\tools\check_wheel_23.py` → код 0.

**Подтверждено:** Оба wheel побайтно одинаковы (178 256 байт). Все 38 модулей совпали с установленными; 32 инструмента в двух сессиях.

Проверка локальной сборки для Windows. Сетевой доступ потребовался установщику готовых зависимостей, не для моделей. Установленный пользовательский профиль не менялся, публикации не было.
