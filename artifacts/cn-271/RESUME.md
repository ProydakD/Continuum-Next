# 2.7.1 — приёмка, волна 2

Результат 24.12.2026 UTC: QA принял **только accepted/**. История — wave1.md.
RC1 на верхнем уровне отклонён из-за 8/12 дополнительных старых вызовов без карты.
После исправления все они совпали с 2.7.0 на обоих профилях. Сравнение
1 280+45, старый клиент, CLI, stdio: qa/README.ru.md. Полная серия — 740,
пропущены 2 (один дополнительно прошёл на Linux, реального MemPalace нет).
accepted/VERIFICATION.txt фиксирует возврат 2.7.0 и повторное применение.
Бюджет: вызовов модели для выпуска нет, счётчик разработки недоступен.

* SHA-256 accepted/DIFF_FILE.patch: 0072a7cb704144cc5e208e89243e88a76899541369afbcce71d79d4f3c98b5bd
* SHA-256 accepted/wheel/continuum_next-2.7.1-py3-none-any.whl: b02116bd003b87ae827ecd5eef245e7fdbc6b0057bd49fd7328a9d66416aa136
* SHA-256 accepted/MODIFIED_FILE.zip: 932e5c845dd0259ec9acdd543abd5e66d1fe9d9102d552161737917be7bd5c6f
* SHA-256 accepted/VERIFICATION.txt: da580b17022cf654d225cb83e924c916647c6f393bcdb4009e42a546989036d7

Из корня, та же локальная копия с патчем, без изменения проекта:
~~~powershell
$kit=(Resolve-Path .work/CN271-T4).Path
$lab=Join-Path $env:TEMP 'c4-7940fff'
& "$lab/v/Scripts/python.exe" -I -B -X utf8 "$kit/check_271.py" --repo "$lab/tx-rc2" --stage after
~~~
Нет разрешения на commit, установку в профиль, push или публикацию. Проверка
реального формата MemPalace остаётся вне испытаний. Релиз 3.0 не создавался.

Дополнительный Linux-прогон wheel с MCP: 24/24 и 2/2 без пропусков, см. linux/README.md.
