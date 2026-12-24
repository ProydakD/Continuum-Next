# Повторить 2.6.1

В чистой копии `49c286b`. Пути ниже задаются из текущего каталога поставки (PowerShell).
Используется Python 3.12, Git, отдельный каталог. После каждой команды проверяйте `$LASTEXITCODE`.
Вызов с существующим `--out` не перезаписывает результат.

```powershell
$kit = (Resolve-Path .work/Continuum-Next-2.6.1-2.7.0).Path
$r = (Resolve-Path artifacts/cn-261).Path
$work = Join-Path $env:TEMP ("verify-" + [guid]::NewGuid().ToString("N"))
git clone --local --no-checkout . "$work/src"
git -C "$work/src" checkout --detach 49c286b59b4a3f83e5d5ecf0a1175af0bd4e6d7d
git -C "$work/src" apply --check "$r/source.patch"
git -C "$work/src" apply "$r/source.patch"
py -3.12 -m venv "$work/venv"
$py = "$work/venv/Scripts/python.exe"
Push-Location "$work/src"
& $py -m pip install ".[ast,mcp,pilot]" numpy
& $py -B -X utf8 "$kit/verify.py"
& $py -B -X utf8 "$kit/verify.py" --repo . --stage after --out "$work/fix261.json"
& $py -B -X utf8 -m unittest discover -s tests -v
& $py -B -X utf8 -m experiments.cn_openapi
& $py -B -X utf8 -m experiments.cn_panel
& $py -B -X utf8 -m experiments.cn_delivery
Pop-Location
& $py -B -X utf8 "$r/recount.py"
```

Для `before` повторите без патча в другой копии с `--stage before` и другим выходом.
Для независимого опыта см. [B1](b1/REPORT.md). Для проверки поставленного архива модуля:
`git apply -p2 PATH/DIFF_FILE.patch` в каталоге, содержащем `client.zip` — копию `BASELINE.zip`.
Затем `python -I -B PATH/probe.py client.zip`, `sh PATH/ROLLBACK.sh client.zip` (Git Bash или Linux),
повторить probe. Архив — для пробы, wheel — для установки. Откат приложения: прекратить запись,
сохранить обе ветви данных, вернуться к старому изолированному клиенту и исходной резервной копии;
записи после копирования автоматически не сливаются. Старые профили пользователя не модифицировались.

Приёмка 2.6.1 завершена. 2.7.0 накладывается на этот срез вторым патчем, не вместо него.
