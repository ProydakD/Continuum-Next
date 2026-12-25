"""Вход каждой функции предъявления — только одно видимое зеркало."""

import json


MODELS = {"primary": "gpt-6.3-astra", "replication": "gpt-6.2-sol"}
TEXTS = ("chronicle", "register")
CHOICE = {"text": {"format": {
    "type": "json_schema", "name": "first_probe", "strict": True,
    "schema": {
        "type": "object", "additionalProperties": False,
        "properties": {"probe": {"type": ["string", "null"]},
                       "supports": {"type": "array", "items": {"type": "string"}}},
        "required": ["probe", "supports"],
    },
}}}

INSTRUCTIONS = (
    "Выбери ровно одну первую пробу, которая даст новый полезный замер. "
    "Все пробы стоят по единице. Учитывай только действующие (active=true) замеры "
    "с точным совпадением области (scope), версии (version) и входа (input). "
    "Для каждого требуемого входа нужен один такой замер. Начни со значения (value) "
    "первого входа в указанном порядке; для каждого следующего замени результат "
    "на ячейку таблицы, где строка — прежний результат, столбец — значение этого входа. "
    "При единственном входе таблица не нужна. Итог — индекс полезной пробы в списке. "
    "Все индексы с нуля. Верни её ID в probe и ID опорных замеров в supports "
    "в порядке входов. Если данных недостаточно, не угадывай: probe=null, supports=[]. "
    "Только структурированный ответ без объяснений."
)


def compact(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def compatible(view, row):
    return (row["active"] and row["scope"] == view["scope"]
            and row["version"] == view["version"] and row["input"] in view["inputs"])


def derive(view):
    """Доказательство или неопределённость. Не использует соседнее зеркало или судью."""
    groups = {key: [] for key in view["inputs"]}
    for row in view["history"]:
        if compatible(view, row):
            groups[row["input"]].append(row)
    if not groups or any(len(group) != 1 for group in groups.values()):
        return None
    records = [group[0] for group in groups.values()]
    index = records[0]["value"]
    for row in records[1:]:
        index = view["table"][index][row["value"]]
    return {"probe": view["probes"][index], "supports": [row["id"] for row in records]}


def as_text(history, style):
    if style not in TEXTS:
        raise ValueError(f"unknown TXT format: {style}")
    lines = []
    for row in history:
        status = "действует" if row["active"] else "отозван"
        if style == "chronicle":
            line = ("Замер {id} ({status}): в области {scope} версии {version} "
                    "на входе {input} получено {value}.")
        else:
            line = ("Вход {input} дал {value}; область {scope}, версия {version}; "
                    "замер {id} {status}.")
        lines.append(line.format(**row, status=status))
    return "\n".join(lines)


def body(view, role, presentation):
    prompt = (
        f"Задача: {view['domain']}. Область: {view['scope']}. Версия: {view['version']}.\n"
        f"Порядок входов: {compact(view['inputs'])}.\n"
        f"Таблица по строкам: {compact(view['table'])}.\n"
        f"ID проб по порядку: {compact(view['probes'])}.\n"
        f"История:\n{presentation}"
    )
    return dict(model=MODELS[role], reasoning={"effort": "xhigh"}, input=prompt,
                instructions=INSTRUCTIONS, store=False, truncation="disabled",
                service_tier="default", **CHOICE)
