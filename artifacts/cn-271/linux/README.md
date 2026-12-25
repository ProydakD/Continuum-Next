# Дополнительный повтор после приёмки: установленный wheel в Ubuntu / WSL

Первый быстрый прогон в Linux не имел дополнительного пакета MCP.
Повтор 24.12.2026 не менял ни байты wheel, ни тесты. Проверены его SHA-256,
импорт из нового site-packages, версия 2.7.1, Python 3.12.3 x86_64, MCP 2.3.0.
**24/24 новых теста**, в том числе два с настоящим stdio, и ещё 2/2 теста
жизненного цикла ветки, включая birth time, прошли без пропусков. Пример
planning_session: преждевременная сдача блокируется, с замером ON подтверждена.
Код 0, [stdout](wsl-wheel.stdout), [stderr](wsl-wheel.stderr).

Глобальные пакеты не устанавливались. uv 0.11.15 собрал зависимости в новый
временный target под платформу x86_64-manylinux_2_39, Python 3.12.3,
только готовые колёса, без кэша и пользовательской конфигурации. Команда и
результаты — linux-deps.*. Скрипт создал одноразовую venv без pip; HOME тоже
указывал на временную область. Здесь не было исходных модулей проекта: только
tests и examples из принятого снимка. Эта проверка дополняет независимую QA
Windows и не является независимой приёмкой всего Linux или поддержкой macOS.

Повтор из PowerShell с установленной Ubuntu и сохранёнными локальными входами:
~~~powershell
$z=Join-Path $env:LOCALAPPDATA 'CN271-T4-results/4034ab883bf86f38'
$rc=(Resolve-Path artifacts/cn-271).Path
$paths=@("$rc/linux/verify_wheel.py","$rc/accepted/wheel/continuum_next-2.7.1-py3-none-any.whl",
         "$z/private/linux-312-wheels-flat.zip","$z/linux-271-tests.zip")
$inside=@($paths | ForEach-Object { wsl.exe -d Ubuntu --exec wslpath -u $_ })
wsl.exe -d Ubuntu --exec python3 -I -B -X utf8 @inside
if ($LASTEXITCODE) { throw 'Linux wheel test' }
~~~
Имена и хеши локальных архивов — [inputs.json](inputs.json). Восстановление
проверено из этой пары архивов, без сетевых обращений из испытуемого.
