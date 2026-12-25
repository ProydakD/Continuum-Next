# Как воспроизвести результаты без сети

Команды ниже — из корня репозитория в PowerShell. Ничего не устанавливают в
профиль пользователя. Эталон проверки — [начальная среда](start.json), CPython
3.13.9 x64 Windows. Более короткие пути внешних каталогов предпочтительны.
Фактические аргументы, stdout, stderr и коды в [logs/](logs/), префиксы путей
в опубликованной части заменены на `%REPO%`, `%LAB%` и `%USERPROFILE%`.
Никакая команда воспроизведения не отправляет запросов модели.

## 1. Проверка поставки

~~~powershell
$ErrorActionPreference = 'Stop'
$t = (Resolve-Path .\artifacts\continuum3-v4).Path
$a = (Resolve-Path .\artifacts\cn-271).Path
$archives = Join-Path $env:LOCALAPPDATA 'CN271-T4-results\4034ab883bf86f38'
function Done { if ($LASTEXITCODE -ne 0) { throw "exit $LASTEXITCODE" } }

python -I -S -B -X utf8 "$a/verify.py"; Done
python -I -S -B -X utf8 "$t/verify.py" --archives "$archives" --deep; Done
python -I -S -B -X utf8 "$t/journey/recount.py"; Done
~~~

Без `--deep` и `--external` проверяются только материалы дерева и их связи.
`--external` добавляет SHA-256 файлов из `data/*.json`, `--deep` также перечитывает
отдельные элементы архивов. Хеш `freeze.json`:
`cf7ec21d7cd3540f85448cb6961fed9465817bca665781b93d3128cf5724a90a`.
Хеши фиксируют состояние, это не подпись. При переносе сохранить структуру
каталогов `artifacts` и внешнего каталога, `--archives` передавать явно.
Для продукта отдельно см. [инструкцию кандидата](../cn-271/README.md).

## 2. Одной командой от первичных записей до таблиц

~~~powershell
$homeRun = Join-Path $env:TEMP ('t4-' + [guid]::NewGuid().ToString('N').Substring(0,10))
$py = "$homeRun\venv\Scripts\python.exe"
$out = "$homeRun\replay"
python -I -S -B -X utf8 "$t/create_env.py" --archives "$archives" --out "$homeRun\venv"; Done
& $py -I -S -B -X utf8 "$t/offline.py" --archives "$archives" --out "$out" --jobs 4 --stage all; Done
& $py -I -S -B -X utf8 "$t/check_receipts.py" "$out/run"; Done
& $py -I -S -B -X utf8 "$t/supplements/contrasts.py" "$out/run"; Done
& $py -I -B -X utf8 "$t/supplements/sensitivity.py" "$out/run" "$out/tables"; Done
~~~

`create_env.py` — необязательный шаг именно для локального CPython 3.13 x64
Windows. Он распаковывает из проверенного собственного кэша 8 пакетов для чтения
(включая NumPy и tiktoken, с лицензиями), без pip, API-клиента, ключа и сети.
Проверенные хеши и версии в [replay-runtime.json](data/replay-runtime.json).
Полный список исходной среды разработки и оплаченного транспорта:
[requirements.txt](delivery/requirements.txt). Это список зафиксированных версий
на Windows, не универсальная инструкция установки на произвольной ОС.

`offline.py` требует **новый** внешний каталог. Он проверяет архивы, разворачивает
принятый wheel и замороженный код, исходные назначения, кэш токенизации, закрытый
эталон и первичку в отдельные подкаталоги. Воссоздаёт копию уже закрытой очереди.
Вызывает `verify → recount → report`. Читает квитанции, не вызывает API и не
генерирует новых ответов. Финальные JSON, CSV и SVG в `$out/audit` и `$out/tables`
сверяются с опубликованными файлами. Локальная учётная запись должна иметь
доступ к закрытым архивам. Без них полное воспроизведение невозможно.

Отдельные стадии в том же порядке: `--stage local`, `--stage receipts`,
`--stage recount` **вместо** `--stage all`. Первые две восстанавливают файлы,
третья считает таблицы. Не повторять восстанавливающий шаг в заполненную папку.
До восстановления очереди `dry-run` и `status` не применимы: без SQLite чтение
даёт ошибку, а не «0 запросов». Для частичного пересчёта только I, III, IV, V
есть `local_recount.py`: после local на каталоге без `local-results` выполнить
`& $py -B -X utf8 "$t/local_recount.py" "$out"`. Этот шаг не обязателен для all.

## 3. Проверка методов, а не повторная оплата

После шага 2:

~~~powershell
$savedCache = $env:TIKTOKEN_CACHE_DIR
$env:TIKTOKEN_CACHE_DIR = "$out\token-cache"
Push-Location "$out\src"
try {
  function T4 { & $py -B -X utf8 -m experiments.continuum3_v4 @args; Done }
  T4 freeze --phase final --out "$homeRun\prereg-check.json"
  T4 status --root "$out\run" --vault "$out\vault"
  T4 dry-run --root "$out\run" --vault "$out\vault"
  T4 budget --root "$out\run" --vault "$out\vault"
  & $py -B -X utf8 -m unittest discover -s experiments/continuum3_v4 -t . -v; Done
  T4 journey --out "$homeRun\journey"
  foreach ($phase in 'open','check') {
    $options = @{
      Python=$py; Source="$out\src"; Run="$homeRun\$phase"; Phase=$phase
      Vault="$homeRun\truth\$phase"; Tokenizer="$out\token-cache"; Jobs=5
    }
    & "$t\delivery\preflight.ps1" @options
  }
} finally {
  Pop-Location
  $env:TIKTOKEN_CACHE_DIR = $savedCache
}
~~~

Содержимое [preflight.ps1](delivery/preflight.ps1): `prepare --phase open|check`,
`verify`, `dry-run`, `budget`, `run --take 2`, `status`, `resume`, на open также
`trajectory_open sync` и `resume`, затем `recount --out …` и
`report --audit … --out …`. После намеренной паузы две готовые единицы не
выполняются повторно. См. [open](logs/open-powershell.stdout), [check](logs/check-powershell.stdout)
и [повтор open в минимальной среде](logs/clean-open.stdout). Для самостоятельного
повтора тестов — [123 чистых теста](logs/clean-tests.stderr). Лабораторные
измерения времени, PID, физические якоря и исходные случайные идентификаторы не
нужно требовать побайтно одинаковыми при **новом** эксперименте. Автономный же
пересчёт журналов использует зафиксированные измерения.

## 4. Исследовательский патч сам по себе

В `delivery/research.patch` только новые файлы `experiments/continuum3_v4`.
[MANIFEST.json](delivery/MANIFEST.json) соответствует экземплярам исходников
и [source.zip](delivery/source.zip). Ядро берётся из принятого wheel, не из
рабочего дерева. Вариант чистой установки исходников **вместо** архива source.zip:

~~~powershell
$src = "$homeRun\patch-src"
$wheel = "$a\accepted\wheel\continuum_next-2.7.1-py3-none-any.whl"
New-Item -ItemType Directory -Path $src | Out-Null
& $py -I -S -B -X utf8 -m zipfile -e $wheel $src; Done
Push-Location $src
try {
  git -c core.autocrlf=false apply --whitespace=error-all --check "$t\delivery\research.patch"; Done
  git -c core.autocrlf=false apply --whitespace=error-all "$t\delivery\research.patch"; Done
  New-Item -ItemType File -Path .\experiments\__init__.py | Out-Null
  & $py -B -X utf8 -m experiments.continuum3_v4 freeze --phase final --out "$homeRun\patch-plan.json"; Done
  if ((Get-FileHash "$homeRun\patch-plan.json").Hash -ne (Get-FileHash "$t\prereg.json").Hash) {
    throw 'unexpected plan'
  }
} finally { Pop-Location }
~~~

## 5. Как была выполнена закрытая серия

Набор **уже оплачен**. Не запускать повторно. При регистрации вычислен новый
случайный ключ вне дерева; `prepare` вызван локально из Python в том же модуле,
не передавая закрытый ключ в командной строке. Точное создание — в
[журнале](logs/final-prepare.json). Якорь и SHA-256 закрытых входов сохранены
в [input-freeze.json](input-freeze.json) до первого обращения. Параметры общего
входа: `python -B -X utf8 -m experiments.continuum3_v4 <операция> --root <серия>
--vault <отдельный каталог>`. Локальные команды `run --jobs 7` и `resume`
не трогают оплаченные слоты. Возобновляют только локальные незаконченные единицы.
Команду `live` вызывал только координатор из отдельной полной среды; фактическое
выполнение с двумя зафиксированными идентификаторами — [здесь](logs/final-live.json).
Её нет в командах повторения. Восстановление после прерывания транспорта
допустимо лишь с исходной очередью, теми же двумя фиксациями и свободными
ранее не резервировавшимися слотами. Не удалять таблицу или квитанцию, не
повторять неизвестное списание, отказанный или незавершённый ответ. Бюджет
не повод создавать новую попытку. Текущая проверка: [статус](logs/closed-status.stdout),
[повторный аудит](logs/closed-dry-run.stdout), [квитанции и тариф](logs/receipts-audit.stdout).

Не открывать `private` испытуемым. Площадка авторов общая, не системная
песочница: авторы закончили работу до закрытой генерации. Измеряемая модель
получила только отправленные байты, без истории сессий и без доступа к каталогу.
Финальный пересчёт не требует чтения .env. Отдельно от данных результатов хранить
контрольные суммы, если дальнейшее редактирование рабочих копий необходимо.

## 6. Независимые проверки на восстановленных данных

После шага 2, из того же PowerShell, но с новым каталогом для независимой
проверки. Понадобятся место для копий исходных журналов и закрытый эталон.
Транспорт и API-клиент не нужны.

~~~powershell
& $py -I -S -B -X utf8 "$t/independent.py" --replay "$out" --out "$homeRun/independent" --role both; Done
& $py -I -S -B -X utf8 "$t/supplements/costs.py" "$t" "$out/run"; Done
~~~

Первый скрипт восстанавливает структуру каталогов проверяющих, запускает
их код в дочерних процессах, сверяет слепой пересчёт V1 и контрпримеры
V2. Это повтор **расчётов**, не новая независимая рецензия и не новая модельная
серия. [При контрольном запуске](logs/sealed-independent.stdout) оба итоговых
JSON совпали побайтно. Тяжёлый повтор вычислителей для всех 856 проектов V1
проводил отдельно: [первый отчёт и команды](roles/V1/README.md),
[сверка физических и логических состояний](roles/V1/replay.json).
Закрытые архивы рецензентов перечислены в [independent.json](data/independent.json).
Никакие значения из повторных прогонов не заменяют измерения первичного запуска.

См. [согласование расхождений](RECONCILIATION.md), [отдельную проверку IV
после фиксации с откатом](supplements/iv-identity/README.md),
[дополнительные испытания ядра](CORE-LINUX.md). В частности, входом для
проверки исправления IV служит отдельная копия исходного стенда, не версия
из промежуточного опыта. Основная команда всегда проверяет исходную серию.
