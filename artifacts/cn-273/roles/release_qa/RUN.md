# Независимая приёмка Continuum Next 2.7.3

**ACCEPT** · клиентский ID `/root/release_qa`, роль release_qa. Запрошены gpt-6.3-astra / xhigh / fork_turns=none, фактические модель, усилие и режим изоляции клиентом не подтверждены. Время UTC: первая зафиксированная проверка комплекта заданий 2026-12-26 07:28:35, старт исполняемого сценария 07:29:41, завершение 07:47:12 (сверка 07:47:30). ОС Windows 11, Python 3.13.9 x64. Рабочая зона C:\Users\User\AppData\Local\Temp\cn273-b074-t6\qa; каталог роли C:\Users\User\Documents\ChatGPT\Continuum-Next\artifacts\cn-273\roles\release_qa.

## Что проверено

- Две независимые распаковки base.zip, архив из Git b0741a9e134ab46352cd19805a2048eb46646940, SHA-256 b5c4397657d49b659245dc5e11aca45fc8d10b9fac46f82410279aaad3431504. Проверены 124 файла комплекта по SHA256SUMS (SHA-256 самого списка 259ca415b16ef66ad782c31dd921688dba4583f6d2a4c47ea8a5a061eee1d807). [База](base/result.json), [контрольные входы](base/kit-inputs.json), [хеши 6 551 файла](base/manifest.json).
- Исходники и wheel 2.7.2 (59b05fc3922d02ac58be38e0426da4c409baf29576ddc74dda4a97926eafbeb3): все восемь JSON совпали с эталонами комплекта. check_273 и extra_273: before 0/0, after 1/1. Точно 24 расхождения из 216, восемь смен выбора и 12 ошибочных промахов из 72. [Приёмка before, выход 0](base/accept-before.stdout); [старая версия как новая, выход 1](base/accept-old-as-new.stdout).
- Проверен source.patch 21f3b31d82cdc5f2075f5752bcf52dfd455320538368667892c0cb54b745a7e6 с [десятью файлами](candidate/expected-delta.json). В planning_history.project для observed пригодность наблюдения определяется до привязки к методу; право голоса остаётся отдельной проверкой. Проверка исходников на независимой копии: [до](clean/repo-check-after.stdout) → [применение](candidate/apply-gate.stdout) → [откат](candidate/reverse-gate.stdout) → [повтор](candidate/reapply-gate.stdout), коды 1 → 0 → 1 → 0. На каждом переходе сверены SHA-256 и состав всего дерева: 6 551 → 6 553 → 6 551 → 6 553, расхождений нет. [Манифест кандидата](candidate/manifest.json), SHA-256 d4d909d718a478b28d75cce1020061cfebc3acb3ecd09ad025598dd7f367e8cb.
- Новые матрицы [исходников](candidate/repo-check-after.stdout) и [wheel](candidate/wheel-check-after.stdout) совпали: 216/216, 14/14, 0 смен выбора. [Промахи исходников](candidate/repo-extra-after.stdout) и [wheel](candidate/wheel-extra-after.stdout): 72/72, из чужой среды/версии учтено 0 голосов. Оба кода 0. [accept.py after, выход 0](candidate/accept-after.stdout) для исходников и wheel: по 248/248 попарных историй и 336/336 границ, F1–F3, 1 280 ответов на 160 снимках без различий, пять сценариев без пропусков, 140/140 пар OpenAPI (110 verified, 30 blocked). Сверены RECORD, METADATA, точка входа CLI, 50 модулей из 56 файлов. [Пересборка после отката и повторного применения](candidate/result.json) с SOURCE_DATE_EPOCH=1798187154 и build --no-isolation --wheel дала прежний SHA-256 49751b101313822f3d13fba414856cf76796d53bd3323c16955d5b293d94502b.
- Изолированная локальная установка [2.7.2](install-verified-272/result.json) и [2.7.3](install-verified-273/result.json) вне репозитория: pip --no-index --no-deps, в чистом venv установлен только continuum-next. До подключения дополнительных пакетов проверены реальный импорт, метаданные, CLI --version и обе матрицы. Затем подключены локальные зависимости из .work\t5\env только во временных venv. [Версии MCP и зависимостей](install-verified-273/mcp-import.stdout).
- [Синтетический профиль 2.7.2](profile3/seed.stdout) → [копия в 2.7.3](profile3/upgrade.stdout) → [изменённая копия в 2.7.2](profile3/old-reader.stdout) и отдельно [восстановление backup через 2.7.2](profile3/restore.stdout). Сопоставлены 26 полных страниц Python Store, установленного CLI JSON и реального MCP stdio для note_rank, score, one_probe. Размер до 24 526 из 24 576 байт канонического JSON. Непривязанный alias расположен на второй странице за 65 замерами одного источника. До патча у B один источник, одно попадание и 2/3, note_rank выбирает B. В 2.7.3 у B 0/0 и 1/2, все три цели выбирают A, у всех 66 строк conflicting_observations и used=false. Отзыв постороннего факта меняет snapshot при неизменном head цели, не меняет конфликт. Отдельно проверены старый snapshot и snapshot+offset после изменения донора, watch, карты и лимита: восемь отказов на каждом интерфейсе (CLI 2, MCP is_error, Store ValueError). Все успешные CLI-вызовы вернули 0.
- Строгие select и finish до подтверждения отказали без изменения логического снимка. Третья задача с локальной проверкой закрыта как verified и прочитана старым клиентом. До обновления и после восстановления — 2 задачи/12 событий, после записи и при чтении старым клиентом — 3/18. Проверены audit, integrity_check, foreign_key_check, DDL, логический снимок, user_version=3 и побайтовое равенство восстановленного файла резервной копии. [Итог профиля](profile3/result.json).

[Итоговая машинная сверка](VERDICT.json): review.py проверил 50 команд, все 26 успешных страниц и восемь отклонений; выход 0. [Контрольные суммы](SHA256SUMS).

## Журналы и ограничения

Команды с точными путями, UTC, кодами выхода, SHA-256 и размерами потоков — в *.command.json; stdout/stderr по соседству без нормализации, включая пустые файлы. У вызовов интерфейсов в profile3/*.json команды и UTC в наносекундах, ответ MCP и SHA-256 канонического ответа Python, рядом фактические потоки CLI. Исходные задания, данные профиля оператора, глобальные настройки и окружение .work\t5\env не изменялись. Рабочие деревья исходников и тестов не редактировались: патч применялся только в отдельной копии. Внешних запросов и публикации не было. Приёмка роли ограничена Windows, чистыми временными БД и переданными версиями. Полный suite, P3, Linux/interop и масштабирование — отдельные проверки координатора.

Сохранены промежуточные сбои стенда, не подменяющие итоговые прогоны:
1. В install-old, install-new и install-isolated-273 после успешной автономной проверки попытка загрузить MCP вернула 1: добавление одного пути не активировало pywin32.pth. Вспомогательная правка через python -c не применилась (SyntaxError при разборе кавычек, поэтому третья установка ещё использовала [старый сценарий](install-old/runner.txt)). Временный .pth с site.addsitedir исправил подключение: [old](optional-old/result.json), [new](optional-new/result.json), затем две установки с нуля в install-verified-* завершились успешно.
2. [profile1](profile1/seed.stderr), выход 1: незарегистрированная в watch проверка alias получила required_observation_unconfirmed. Стенд связал с реальными файлами каждый источник. В profile2 все четыре клиентские стадии вернули 0, но проверяющий процесс завершился с 1: [ранний сценарий](profile2/runner.txt) ожидал совпадения служебного schema_version SQLite между исходником и новой резервной БД (фактически 19 и 1). Логический снимок и audit уже совпадали. В profile3 повторены все стадии, отдельно проверены фактический DDL, user_version, iterdump и хеш файла backup при восстановлении. Внутренний счётчик SQLite отражён в отчёте отдельно.
3. [Версия драйвера на старте базы](base/runner-start.txt) отличается от gates.py только проверкой версии будущего кандидата: extra_273 не имеет поля version_match, сверяются version и expected_version. Проверки исходной версии не менялись.

## Повторение без перезаписи журналов

Из корня проекта в PowerShell. Нужны переданный неизменённый комплект, Python с локальными build, AST, MCP и pip, принятый wheel. Для воспроизведения независимого прогона все скрипты копируются в пустой каталог. Исходные результаты не перезаписываются. Команды приведены последовательно; в зафиксированном прогоне независимые этапы частично шли одновременно.

~~~powershell
$R = (Get-Location).Path
$K = "$R\.work\CN273-T6"
$py = "$R\.work\t5\env\Scripts\python.exe"
$release = "$R\artifacts\cn-273"
$work = Join-Path $env:TEMP ('cnqa-' + [guid]::NewGuid().ToString('N').Substring(0,8))
$o = Join-Path $work 'roles\release_qa'
$qa = Join-Path $work 'qa'
New-Item $o -ItemType Directory -Force | Out-Null
Copy-Item -Path "$release\roles\release_qa\*.py" -Destination $o
Copy-Item -LiteralPath "$release\BASE.json","$release\source.patch" -Destination $work
$wheel = "$release\accepted\wheel\continuum_next-2.7.3-py3-none-any.whl"
$sha = '49751b101313822f3d13fba414856cf76796d53bd3323c16955d5b293d94502b'
git archive --format=zip -o "$work\base.zip" b0741a9e134ab46352cd19805a2048eb46646940
if ($LASTEXITCODE) {throw 'archive'}
function Run-QA([string]$script) {
    & $py -I -B -X utf8 "$o\$script.py" $K $qa @args
    if ($LASTEXITCODE) {throw $script}
}
Run-QA gates "$work\base.zip"
Run-QA clean "$work\base.zip"
Run-QA candidate $wheel $sha
Run-QA install old
Run-QA install new $wheel $sha
Run-QA optional old
Run-QA optional new
Run-QA install verified-272
Run-QA install verified-273 $wheel $sha
Run-QA profile-run profile3
& $py -I -S -B -X utf8 "$o\review.py"
if ($LASTEXITCODE) {throw 'review'}
~~~
