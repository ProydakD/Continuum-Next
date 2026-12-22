# 098 · Проверить итоговое ядро на двух версиях Python и переустановить пересобранный пакет

Ветка `next100/098` · начало `2d98b5dfb0fd`.

## Что есть перед опытом

Код изменился после первой сборки. Даже корректная контрольная сумма из 096 не описывает исправленный клиент. По отдельности уже проверены история и архивный контракт.

## Выбор

**Проверяю:** Взять за основу дерево 097. Прогнать основной набор на CPython 3.13 и 3.12 в разных распаковках, повторить приёмку и обновление, проверить воспроизводимость wheel и установку вне исходников.

Другие варианты:
- Принять результаты 094 и 096 без нового прогона.
- Одновременно обновить установленный пользовательский клиент и базу.

Выбор отделяет ошибку среды от регрессии программы. Старые отчёты остаются измерениями старого кода. Опциональные пропуски и повторы учитываю отдельно.

## Ход работы

Взял чистые архивы `2d98b5dfb0fd`. На 3.13.9 из 381 проверки прошли 380, одна пропущена (внешний формат MemPalace/ChromaDB). На 3.12.7 и минимальной поддерживаемой 3.11.15 отдельно проверил запуск без части дополнений и с ними. Для 3.11 установил переносимый интерпретатор только во внешнюю папку, без реестра и PATH. Первая обёртка нашла два имени одного файла, исправил её: выбирается единственный разрешённый путь. В основных прогонах прошли 365 и 364 проверки соответственно. В изолированных venv выполнил пропущенные сценарии MCP и NumPy, затем сравнил множество полных имён тестов, не складывая повторы. Сводчик сначала не распознал форму `Ran 1 test`; учёл единственное число, перепроверил итог по полным именам. Во всех трёх случаях это одни и те же 380 проверок.

Повторил сборку из двух чистых каталогов с параметрами 096. Оба файла совпали (178 362 байта, SHA-256 `d6a0a938f4116e753fb636b714227bf6bac249fa9e20ac9ec811c5880edd92d3`). Заново установил новый wheel только в тестовых средах. Все 38 модулей совпали с исходниками на трёх интерпретаторах. В stdio — 32 инструмента в двух сессиях. Проверка перехода с 2.3.1 подтвердила возврат и неизменность событий.

На этом же дереве прошли 39 складских тестов, 80/80 параллельных открытий, все аудиты и 10/10 решений повторного применения. После исправления шага 071 повторил обе поисковые панели: во всех 113 строках первые ответы и ранги совпали с результатами кандидата 053. Это повтор старой разметки, не новый контрольный набор. [Матрица, версии, отпечатки и пропуски](acceptance.json).

## Проверка

- `py -3.12 -B -X utf8 -c import sys,importlib.util; print(sys.version); print({a:bool(importlib.util.find_spec(a)) for a in ('mcp','httpx','dotenv')})` → код 0.
- `python -B -X utf8 -m unittest discover -s stock_audit -v` → код 0 · 39 тестов.
- `python -B -X utf8 tools/cold_start.py` → код 0.
- `python -B -X utf8 tools/audit_release.py` → код 0.
- `python -B -X utf8 tools/audit_pilots.py` → код 0.
- `python -B -X utf8 -m experiments.comparison artifacts/comparison-01 --audit` → код 0.
- `python -B -X utf8 -m experiments.comparison artifacts/comparison-02 --audit` → код 0.
- `python -B -X utf8 -m experiments.comparison artifacts/comparison-02 --check-use` → код 0.
- `python -B -X utf8 tools/development_pilot.py` → код 0.
- `python -B -X utf8 -m pip wheel --disable-pip-version-check --no-index --no-build-isolation --no-deps --wheel-dir $OUT\package-final\one\dist .` → код 0.
- `python -B -X utf8 -m tools.upgrade_check_24` → код 0.
- `python -B -X utf8 -m pip wheel --disable-pip-version-check --no-index --no-build-isolation --no-deps --wheel-dir $OUT\package-final\two\dist .` → код 0.
- `python -B -X utf8 -m pip --python $OUT\package-24\venv\Scripts\python.exe install --no-index --disable-pip-version-check --force-reinstall --no-deps $OUT\package-final\two\dist\continuum_next-2.4.0-py3-none-any.whl` → код 0.
- `python -B -X utf8 -m pip --python $OUT\package-24\venv\Scripts\python.exe check --disable-pip-version-check` → код 0.
- `$OUT\package-24\venv\Scripts\continuum-next.exe --version` → код 0.
- `$OUT\package-24\venv\Scripts\python.exe -I -B -X utf8 $REPO\tools\check_wheel_24.py $OUT\package-final\two\dist\continuum_next-2.4.0-py3-none-any.whl` → код 0.
- `$OUT\package-24\venv\Scripts\python.exe -I -B -X utf8 $REPO\tools\check_wheel_23.py` → код 0.
- `uv python install 3.11 --install-dir $OUT\python-min --no-bin --no-registry --no-config --no-cache --no-progress` → код 0.
- `$OUT\python-min\cpython-3.11.15-windows-x86_64-none\python.exe --version` → код 0.
- `$OUT\python-min\cpython-3.11.15-windows-x86_64-none\python.exe -B -X utf8 -m continuum_next --json demo` → код 0.
- `py -3.12 -B -X utf8 -m unittest discover -s tests -v` → код 0 · 381 тестов.
- `uv venv --offline --no-project --python $OUT\python-min\cpython-3.11.15-windows-x86_64-none\python.exe $OUT\package-final\minimal-mcp` → код 0.
- `python -B -X utf8 -m pip --python $OUT\package-final\minimal-mcp\Scripts\python.exe install --no-input --disable-pip-version-check --only-binary=:all: --quiet --retries 1 --timeout 20 $OUT\package-final\two\dist\continuum_next-2.4.0-py3-none-any.whl[mcp] pydantic==2.13.4` → код 0.
- `$OUT\package-final\minimal-mcp\Scripts\python.exe -I -B -X utf8 $REPO\tools\check_wheel_24.py $OUT\package-final\two\dist\continuum_next-2.4.0-py3-none-any.whl` → код 0.
- `$OUT\package-final\minimal-mcp\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -k mcp -v` → код 0 · 16 тестов.
- `$OUT\python-min\cpython-3.11.15-windows-x86_64-none\python.exe -B -X utf8 -m unittest discover -s tests -v` → код 0 · 381 тестов.
- `python -B -X utf8 -m pip --python $OUT\package-final\minimal-mcp\Scripts\python.exe install --no-input --disable-pip-version-check --only-binary=:all: --quiet --retries 1 --timeout 20 numpy>=1.26,<3` → код 0.
- `$OUT\package-final\minimal-mcp\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -p test_global_memory.py -k invalid_multilingual -v` → код 0 · 1 тестов.
- `uv venv --offline --no-project --python $PY312 $OUT\package-final\alt-mcp` → код 0.
- `python -B -X utf8 -m pip --python $OUT\package-final\alt-mcp\Scripts\python.exe install --no-input --disable-pip-version-check --only-binary=:all: --quiet --retries 1 --timeout 20 $OUT\package-final\two\dist\continuum_next-2.4.0-py3-none-any.whl[mcp] pydantic==2.13.4` → код 0.
- `$OUT\package-final\alt-mcp\Scripts\python.exe -I -B -X utf8 $REPO\tools\check_wheel_24.py $OUT\package-final\two\dist\continuum_next-2.4.0-py3-none-any.whl` → код 0.
- `$OUT\package-final\minimal-mcp\Scripts\python.exe -I -B -X utf8 -c import sys,sqlite3,json,continuum_next as c;from importlib.metadata import version;print(json.dumps(dict(python=sys.version.split()[0],sqlite=sqlite3.sqlite_version,package=c.__version__,mcp=version("mcp"))))` → код 0.
- `$OUT\package-final\alt-mcp\Scripts\python.exe -I -B -X utf8 -c import sys,sqlite3,json,continuum_next as c;from importlib.metadata import version;print(json.dumps(dict(python=sys.version.split()[0],sqlite=sqlite3.sqlite_version,package=c.__version__,mcp=version("mcp"))))` → код 0.
- `$OUT\package-24\venv\Scripts\python.exe -I -B -X utf8 -c import sys,sqlite3,json,continuum_next as c;from importlib.metadata import version;print(json.dumps(dict(python=sys.version.split()[0],sqlite=sqlite3.sqlite_version,package=c.__version__,mcp=version("mcp"))))` → код 0.
- `python -B -X utf8 tools/search_transfer.py docs/next-100/055/blind-search.json --sha256 7dddf823effffc76668372a5e6e6f6f0eb9a3757ae1c784c3b04bc0fa6fd476d` → код 0.
- `python -B -X utf8 tools/search_transfer.py docs/next-100/059/contrast-search.json --sha256 ba3a630bb5405d63804f5a8a023c2bd087fa724150df34bc68ada04e8eec196a` → код 0.
- `$OUT\package-final\alt-mcp\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -k mcp -v` → код 0 · 16 тестов.
- `python -B -X utf8 -m unittest discover -s tests -v` из изолированного архива 097 с Python 3.13.9 → код 0 · 381 тест, 1 пропуск.

**Подтверждено:** На Python 3.11, 3.12 и 3.13 совпали 380 успешных тестов с учётом дополнений. Две сборки 2.4.0 идентичны.

Windows AMD64, SQLite 3.45.3 и 3.50.4. Отдельная проверка внешнего формата MemPalace/ChromaDB осталась пропущенной, веса ONNX не загружались. Архивные аудиты не являются новыми обращениями к моделям. Пользовательский клиент не обновлялся.
