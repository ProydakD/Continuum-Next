# Дополнение к приёмке ядра 2.7.1: полный прогон Ubuntu в WSL

Эта дополнительная проверка сделана после фиксации продукта и исследовательской
серии, не меняет ни одного файла или хеша в [исходной поставке](../cn-271/README.md).
На момент её закрытия на Linux были только целевые проверки. Независимая QA —
по-прежнему Windows; дополнительное исполнение на Linux провёл координатор.
Нет утверждения о macOS, отдельном физическом Linux-сервере или реальном
пользовательском профиле.

| Среда | Прошли | Пропуски | Ошибки / сбои |
|---|---:|---:|---:|
| Windows 11, Python 3.13.9 | 738/740 | 2 | 0 |
| WSL Ubuntu, Python 3.12.3, до Node и NumPy | 736/740 | 4 | 0 |
| WSL Ubuntu, дополнительно Node 24.15.0 и NumPy 2.5.5 | 738/740 | 2 | 0 |

По именам это одни и те же 740 тестов: **737** успешны на обеих системах,
**739** хотя бы на одной. Windows пропустила Linux birth time, Linux — длинные
Windows-пути; на соответствующей ОС каждый из этих двух тестов прошёл. В обоих
полных прогонах пропущена интеграция с MemPalace и ChromaDB. Позднее она
пройдена на отдельном окружении ниже. Глобальные
инструменты, домашние каталоги, рабочие журналы не изменялись. На Linux тест
локального чтения Node и тест восстановления многоязычной группы сначала
были пропущены. После изолированного добавления зависимостей пройдены в составе
всего набора. Один и тот же тест не суммируется между запусками.

- [Первый прогон](logs/ubuntu-full-source.stderr), [второй](logs/ubuntu-full-optional.stderr)
  и [версии, источники и stdio](logs/ubuntu-full-optional.stdout).
- [Сверка имён](logs/core-platforms-verified.stdout), [алгоритм](supplements/platforms.py).
  В первой попытке сопоставления журналов учтено только 732 строки Windows
  из-за многострочного вывода asyncio; [ошибка](logs/core-platforms.stderr)
  сохранена. Снова сопоставлены все 740 имён после учёта сообщений о тайминге.
- [Хеши начальных зависимостей и снимка](data/wsl.json) · [дополнительные два
  пакета](data/wsl-extras.json). Хеш бинарного архива Node совпал с
  [контрольной суммой разработчика](https://nodejs.org/en/blog/release/v24.15.0).
  Только локальные пакеты из внешнего каталога, не включены в продукт.
- [Код](supplements/core_linux.py) проверяет базу, SHA патча и зависимости,
  распаковывает git archive в новую временную папку, проверяет каждый меняемый
  файл до и после git apply и запускает suite без глобальной установки.

## Повтор из PowerShell

Нужны Git, WSL с дистрибутивом Ubuntu и Python 3.12 x64 в нём. Никакой
загрузки при повторе. Для начального прогона опустить два последних входа.

~~~powershell
$z=Join-Path $env:LOCALAPPDATA 'CN271-T4-results/4034ab883bf86f38'
$rc=(Resolve-Path artifacts/cn-271/accepted).Path
$t=(Resolve-Path artifacts/continuum3-v4).Path
$base=Join-Path $env:TEMP (([guid]::NewGuid().ToString('N'))+'.tar')
git archive --format=tar --output=$base 7940fff141ddd054cd996d32508b098edc7d7456
if ($LASTEXITCODE) { throw 'git archive' }
$paths=@("$t/supplements/core_linux.py",$base,"$rc/DIFF_FILE.patch","$rc/files.json",
         "$z/private/linux-312-wheels-flat.zip",
         "$z/private/linux-optional/node-v24.15.0-linux-x64.tar.xz","$z/private/linux-optional/np-312.zip")
$inside=@($paths | ForEach-Object { wsl.exe -d Ubuntu --exec wslpath -u $_ })
wsl.exe -d Ubuntu --exec python3 -I -B -X utf8 @inside
if ($LASTEXITCODE) { throw 'full Linux tests' }
python -I -S -B -X utf8 "$t/supplements/platforms.py"
~~~

Последняя команда сверяет **сохранённые** журналы, а не stdout нового запуска.
Для повторной установки и проверки wheel см. [отдельный контроль](../cn-271/linux/README.md).

## Дополнение Windows: последний пропуск полного набора

**Все 740 имён имеют успешный запуск хотя бы в одном окружении.** Это
объединение, не утверждение о 740 тестах за один прогон. [Сверка имён и
пересечений](logs/combined-coverage.stdout) проверяет, что из 15 успешных
проверок импорта ровно одна закрыла прежний пропуск обоих полных прогонов.

* На Windows 11 в отдельном CPython 3.13.9 x64 проверен принятый wheel:
  совпали 50 модулей, SHA-256 тестов, инструмента экспорта и примера.
  Это локальная совместимость с MemPalace 3.12.0, ChromaDB 1.5.9,
  tokenizers 0.22.2, onnxruntime 1.32.0. [Версии 82 пакетов](logs/interop-versions.stdout),
  [проверка зависимостей](logs/interop-dependency-check.stderr).
* Это штатный тест на четырёх искусственных записях, а не работа с памятью
  проекта. Два хранилища: chroma и sqlite_exact. Локальная библиотечная
  функция чтения используется без запуска MCP-сервера; дочерний Python
  запрещает socket.connect, временный профиль не содержит пользовательских
  данных. Сравниваются исходные байты, два логических документа выбранного
  проекта, повтор по JSONL и полным ответам локальной функции. Отдельно
  отвергается незаконченная группа в другом проекте.
* При создании окружения uv отклонил несовместимые флаги (код 2), затем
  обнаружен промах локального кэша (код 1). Для установки извне использованы
  только бинарные колёса из PyPI в отдельной среде. В [первой проверке](logs/interop-wheel-tests.stderr)
  сам интеграционный тест прошёл, но для соседнего CLI-теста не скопирован
  examples/mempalace.jsonl. Исправлен состав временной копии, ни тесты, ни
  wheel не изменялись. [Полная группа 15/15](logs/interop-fixture-tests.stderr)
  и [ещё 15/15 из закрытого архива](logs/interop-offline.stderr) без пропусков.
* [Манифест](data/interop.json) и [снимок модулей](supplements/interop-fixture.json).
  Архив только для воспроизведения владельцем на этой платформе, не часть
  поставки пакета. Поддержка других версий и импорт пользовательских данных
  этим не проверены. В выпуск не вносились новые изменения после QA.

Повтор полностью локальный, из корня репозитория:

~~~powershell
$t = (Resolve-Path artifacts/continuum3-v4).Path
$scratch = Join-Path $env:TEMP ('io-' + [guid]::NewGuid().ToString('N').Substring(0,8))
python -I -S -B -X utf8 "$t/supplements/interop.py" --out "$scratch"
if ($LASTEXITCODE) { throw 'interop' }
python -I -S -B -X utf8 "$t/supplements/coverage.py"
if ($LASTEXITCODE) { throw 'coverage' }
~~~

Последний скрипт заново вычисляет покрытие по сохранённым первичным журналам.
