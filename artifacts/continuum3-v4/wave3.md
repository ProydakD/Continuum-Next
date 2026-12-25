# Transfer4 — волна 3: фиксация

Срез 24.12.2026 UTC: предыдущие волны wave1.md, wave2.md. 13 независимых поручений,
включая QA и S, завершены до генерации контрольного seed; для 5 продолжений
использованы прежние сессии. Параметры запроса и подтверждённые поля раздельно
в agents-freeze.json. Интеграционный повтор: open, check, journey, 123 теста прошли.
Прежние прогоны — только отладка. Принятая 2.7.1: см. core.json. SHA-256:

- freeze.json cf7ec21d7cd3540f85448cb6961fed9465817bca665781b93d3128cf5724a90a
- pin (канонический JSON без LF) 4034ab883bf86f384cff6ab453f98103f190ba5fe90b4b1a313b28c28ad4edab
- delivery/research.patch 559557af22dccc7264ff8f33d7d863ccdb4148c4ae9f54c1c35c3c9209a11ebe
- delivery/source.zip 1094c6ea64a60d88d9e3a01c954d4a8be6f09b1ec8240f92232ddc0339fea984

Финальное размещение: отдельный каталог final и закрытое хранилище private/final
под локальным $lab. Никаких повторных подготовок на этом наборе.
Просмотреть накопленное состояние после подготовки:
~~~powershell
$lab=Join-Path $env:TEMP 'c4-7940fff'
$env:TIKTOKEN_CACHE_DIR="$lab/token-cache"
Push-Location "$lab/seal1"
try {
  & "$lab/v/Scripts/python.exe" -B -X utf8 -m experiments.continuum3_v4 status --root "$lab/final" --vault "$lab/private/final"
} finally { Pop-Location }
~~~
Далее — завершить только запланированные попытки, проверить первичку и получить
независимые заключения V1 и V2. До генерации — ноль сетевых обращений по II.
Пределы: 208, 4 млн входящих, 851 968 выходных, 25 000 с, 9 USD. См. plan.json
и input-freeze.json после подготовки. Не возобновлять UNKNOWN, REJECTED и завершённые
слоты, не проводить повторный транспорт; строго один оператор.
