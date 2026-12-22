# 094 · Отделить версию продукта от замороженных научных протоколов

Ветка `next100/094` · начало `967753a01594`.

## Что есть перед опытом

Новые операции не соответствуют метке клиента 2.3.1. Стенды continuum3_v2 и continuum3_v3 намеренно принимают только отпечаток прежнего ядра. Изменять их закрепления нельзя.

## Выбор

**Проверяю:** Назвать локальную версию 2.4.0, проверить согласие метаданных с CLI, показать запуск исторических проверок на точном Git-снимке и их отказ на новом ядре.

Другие варианты:
- Обновить старые константы CORE вместе с расширением ядра.
- Оставить для несовпадающих наборов модулей одну и ту же версию клиента.

Пользователь должен видеть, что воспроизводится, а что пересчитано на изменённой версии. Тег, публикация и установка глобально в этот шаг не входят.

## Ход работы

Согласовал pyproject, версию пакета и навигацию в README. Оба исторических `versions()` на исходном состоянии дали 2.3.1 и SHA-256 `7d350a747dd7dad87a009a41e1d070c2c153276633d77c822ad78e8d77b5bff4`. На текущем ядре оба завершились ожидаемым отказом drift. Запустил check на отдельной чистой распаковке: 6 400 конечных случаев, 768 графов, 24 блока.

## Исторический снимок

Для проверки старых протоколов из корня Git (PowerShell, Python 3.13.9) возьмите новую папку. Так сохраняются LF и исходные версии файлов, не требуется откат текущей ветки. Выполняйте дальнейшие команды [стенда 3.x](../../../experiments/continuum3_v3/README.md) только из этой распаковки.

```powershell
$old = Join-Path $env:TEMP ("continuum-231-" + [guid]::NewGuid())
$zip = "$old.zip"
git archive --format=zip -o $zip 365d2af59e15aec4da83a89fc8bb033c8ad70968
if ($LASTEXITCODE) { throw 'git archive failed' }
python -m zipfile -e $zip $old
if ($LASTEXITCODE) { throw 'extraction failed' }
Push-Location $old
try { python -B -X utf8 -m experiments.continuum3_v3 check artifacts/continuum3-v3/final } finally { Pop-Location }
```

## Проверка

- `python -B -X utf8 -m continuum_next --version` → код 0.
- `python -B -X utf8 -c from experiments.continuum3_v2.protocol import versions; v=versions(); print(v["core"],v.get("core_hash", v.get("core_sha256")))` → код 0.
- `python -B -X utf8 -c from experiments.continuum3_v3.codec import versions; v=versions(); print(v["core"],v.get("core_hash", v.get("core_sha256")))` → код 0.
- `python -B -X utf8 -c from experiments.continuum3_v2.protocol import versions; v=versions(); print(v["core"],v.get("core_hash", v.get("core_sha256")))` → код 1.
- `python -B -X utf8 -c from experiments.continuum3_v3.codec import versions; v=versions(); print(v["core"],v.get("core_hash", v.get("core_sha256")))` → код 1.
- `python -B -X utf8 -m experiments.continuum3_v3 check artifacts/continuum3-v3/final` → код 0.

**Принято:** Локальный CLI 2.4.0. Прежняя версия 2.3.1 подтвердила 24 блока замороженного опыта, 0 обращений к API.

Проверка протокола не является новым измерением переноса опыта. Архивы, их код и отпечатки не изменены. 2.4.0 — версия локальной сборки, не публикация.
