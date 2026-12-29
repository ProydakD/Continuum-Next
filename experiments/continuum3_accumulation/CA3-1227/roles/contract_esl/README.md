# Наблюдаемое поведение правил ESLint

Прочитано 21 обращение. Для 19 из них подготовлен 31 пример. В 12 примерах ожидается отсутствие сообщений. Для двух обращений проверка не задана: причина указана ниже и в соответствующем поле `basis`.

## Методика и границы

Каждое обращение прочитано отдельно по прямой ссылке. Основание — исходное описание, а не последующее обсуждение или реализация. В `public.jsonl` сохранены порядок описи, ссылка и время доступа в UTC. Примеры написаны заново для статического разбора. Для синтаксиса, требующего явной редакции языка, указаны параметры разбора; имена модулей условны. Другое правило из описания конфликта не включается, например при проверке пробела в [#3392](https://github.com/eslint/eslint/issues/3392).

`count` — ожидаемое число сообщений только указанного правила до исправления. Ошибка синтаксиса не считается сообщением. Значение `null` означает, что соответствующее свойство не проверяется. Проверены формат данных, соответствие описи и контрольные суммы. JavaScript и ESLint не запускались: фактическое поведение конкретных версий не измерялось.

- В [#8682](https://github.com/eslint/eslint/issues/8682) автор допускает и пропуск исправления. Здесь выбран его первый вариант: снять скобки и сохранить пробел после `async`. Только для этого примера задан `output`.
- В [#11629](https://github.com/eslint/eslint/issues/11629) нужен конец подсветки. За диапазон взята пара из обратной косой черты и точки (колонки 14–15, исключающая граница 16). Это уточнение для своего примера: [описание правила](https://eslint.org/docs/latest/rules/no-useless-escape) объясняет лишнее экранирование, но не задаёт колонку.
- В [#7879](https://github.com/eslint/eslint/issues/7879) и [#8501](https://github.com/eslint/eslint/issues/8501) у каждого примера нарушено требование только с одной стороны скобок. Для именованных объявлений сверены [названия опций и смысл режимов](https://eslint.org/docs/latest/rules/object-curly-newline).
- В [#3289](https://github.com/eslint/eslint/issues/3289) нужна строка начала сообщения. Её нельзя проверить имеющимися полями. В [#12737](https://github.com/eslint/eslint/issues/12737) автор явно не определил результат для `export *`. Общие сведения об [importNames](https://eslint.org/docs/latest/rules/no-restricted-imports) не заменяют ответ в исходной постановке. Обе записи оставлены с `cases: []`.

## Опись

| Обращение | Правило | Ожидаемые количества по примерам |
| --- | --- | --- |
| [#3353](https://github.com/eslint/eslint/issues/3353) | `arrow-parens` | 0, 0 |
| [#8682](https://github.com/eslint/eslint/issues/8682) | `arrow-parens` | 1 |
| [#8175](https://github.com/eslint/eslint/issues/8175) | `no-extra-parens` | 1, 1 |
| [#16490](https://github.com/eslint/eslint/issues/16490) | `key-spacing` | 0, 0 |
| [#5789](https://github.com/eslint/eslint/issues/5789) | `no-extra-parens` | 0 |
| [#3392](https://github.com/eslint/eslint/issues/3392) | `comma-spacing` | 0, 0 |
| [#13045](https://github.com/eslint/eslint/issues/13045) | `prefer-numeric-literals` | 1 |
| [#5803](https://github.com/eslint/eslint/issues/5803) | `default-case` | 0, 1 |
| [#11629](https://github.com/eslint/eslint/issues/11629) | `no-useless-escape` | 1 |
| [#6135](https://github.com/eslint/eslint/issues/6135) | `generator-star-spacing` | 0 |
| [#7879](https://github.com/eslint/eslint/issues/7879) | `padded-blocks` | 1, 1 |
| [#5726](https://github.com/eslint/eslint/issues/5726) | `no-constant-condition` | 1, 1 |
| [#3289](https://github.com/eslint/eslint/issues/3289) | `no-spaced-func` | нет примеров |
| [#8501](https://github.com/eslint/eslint/issues/8501) | `object-curly-newline` | 1, 1 |
| [#7594](https://github.com/eslint/eslint/issues/7594) | `no-return-await` | 1, 0 |
| [#12808](https://github.com/eslint/eslint/issues/12808) | `no-dupe-class-members` | 1, 1 |
| [#6583](https://github.com/eslint/eslint/issues/6583) | `no-unreachable` | 1 |
| [#12737](https://github.com/eslint/eslint/issues/12737) | `no-restricted-imports` | нет примеров |
| [#10034](https://github.com/eslint/eslint/issues/10034) | `new-parens` | 1, 0 |
| [#7147](https://github.com/eslint/eslint/issues/7147) | `no-restricted-properties` | 2 |
| [#8469](https://github.com/eslint/eslint/issues/8469) | `no-unexpected-multiline` | 1, 0 |
