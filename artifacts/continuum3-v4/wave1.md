# Transfer4 — передача, волна 1 (24.12.2026 UTC)

Старт: main 7940fff141ddd054cd996d32508b098edc7d7456, 8 слотов исполнителей.
Окружение: start.json. Исходная копия без изменений. Назначения: agents.json.
Комплект 41/41. Контроль Transfer3: logs/historical.stdout SHA-256
a7a1b6c7733ea194871794419a51482ac10c5955eead8bbd5e58a637b89030a2.
Версия httpx 0.29.0 не годится историческому пилоту; после установки 0.28.1
в отдельное окружение 83/83. Старые тела не отправлялись.

Открытая часть: G/O/B/M/L в работе, контракты в experiments/continuum3_v4.
Ожидаются QA,T,A,X,S, финал и независимые V1/V2. До сдачи авторов закрытый
seed не генерировать. Новых отправок 0; пределы см. start.json.
Ближайшее действие — приёмка 2.7.1, затем открытый прогон.

    $w=Join-Path $env:TEMP 'c4-7940fff'
    & "$w/v/Scripts/python.exe" -I -B -X utf8 .work/CN271-T4/check_271.py --repo "$w/candidate" --stage after
    & "$w/v/Scripts/python.exe" -B -X utf8 -m unittest discover -s experiments/continuum3_v4 -t . -v

