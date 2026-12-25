# T5 transport / контракт плана v1, журнал v2

Полные команды, ограничения и примеры — [src/transport/README.md](../../../../experiments/continuum3_v5/transport/README.md).
Сохраняется интерфейс плана v1. Для большого блока вместо массива assignments допустим
поток: prepare DB --plan header.json --rows rows.jsonl, header без assignments. Идентификатор
series уникален для каждого блока, stage и версии; одна БД на подсерию.
Для VI отдельная открытая prepare DB --vi-calibration и append DB --vi-calibration.
Оба сетевых режима поддерживают --workers N (параллельность соединений).
У записи есть timestamps prepared, sent, finished UTC. sent — начало отправки,
не доказательство получения. В result добавлены profile_match, rate_limits, price.
Подробности расходов: offline-recount DB. Успех задания оценивается отдельно.

Из `.work/t5/transport/src`: `python -B -X utf8 -m transport prepare DB --calibration` создаёт один локальный SQLite журнал открытой калибровки III (по одному строгому JSON-ответу primary и replication, без инструментов); затем `python -B -X utf8 -m transport dry-run DB`, `audit DB --export private.jsonl`, только у координатора `live DB --coordinator` или `resume DB --coordinator` (штатный OPENAI_API_KEY, https://api.openai.com/v1/responses), `status DB`, `offline-recount DB [--rates rates.json]`, `receipts DB --export private-results.jsonl`. После интеграции модуль `experiments.continuum3_v5.transport`. Никаких секретов в CLI, plan, журнале, стенде или отчётах. Каталог DB и экспорта закрытый, не у агента.

III и VI: `prepare DB --plan plan.json`. Авторы поставляют JSON-объекты; импорт транспорта для их создания не нужен. Одна серия — неизменяемый план (обе роли допустимы) в порядке запуска:
```json
{
 "series":"III-check-v1", "stage":"check", "builder":"version-or-immutable-hash",
 "contracts":{"choice":{"text":{"format":{"type":"json_schema","name":"choice","strict":true,"schema":{"type":"object","properties":{"choice":{"type":"string"}},"required":["choice"],"additionalProperties":false}}}}},
 "assignments":[
  {"study":"III","project":"p1","world":"w1","branch":"TXT","role":"primary","repeat":0,"step":0,
   "phase":"choice","body":{"model":"gpt-6.3-astra","reasoning":{"effort":"xhigh"},"store":false,"truncation":"disabled","input":"Choose","text":{"format":{"type":"json_schema","name":"choice","strict":true,"schema":{"type":"object","properties":{"choice":{"type":"string"}},"required":["choice"],"additionalProperties":false}}}}}
 ]
}
```
- stage: calibration, dev, check, final. Назначение — ровно приведённые 9 ключей, осмысленные непустые строки project/world/branch, repeat целое >=0, step 0. На каждого читателя отдельное назначение: primary gpt-6.3-astra, replication gpt-6.2-sol. Оба xhigh. У III одна фаза, все строго с одним `text`, повторные обращения не заменяют независимые реплики. Метаданные отбора, судьи и т.п. не класть в body. Вход — строка или список сообщений user с текстовым content; инструкции отдельно в instructions.
- VI: `contracts` — отображение фазы в `{"tools":[...],"tool_choice":"auto","parallel_tool_calls":false}` (непустые локальные функции type=function, name, description, parameters, strict=true); эти три поля входят без изменения в body; input — список сообщений, включая первый шаг. Без previous_response_id, conversation, reasoning items, include и API-ключей. Для продолжения `append DB --step step.json` передать `{"parent":"dispatch_id","phase":"work","outputs":[{"type":"function_call_output","call_id":"call_...","output":"текст"}]}` по одному результату в порядке для **всех** вызовов родительской квитанции. Транспорт сам сохраняет предыдущий явный input, function_call и результаты, присоединяет объявленную фазу и новый step. Исполнение инструментов, принятие патча и локальная оценка остаются за VI.
- `receipts` JSONL, запись на попытку: ключи назначения без body, поля assignment_id, dispatch_id, attempt, state, body_sha256, result (или null). В result: transport, status, response_id, model, text, calls (список function_call с type/name/call_id/arguments), parsed, format_valid, usage, reason. Успех задания оценивает только независимый судья. Все приватные результаты остаются у координатора. Повторные `live`/`resume` отправляют только prepared, пропуская sending и terminal. Повтор после явно подтверждённого отказа только отдельно.
