"""Чистые шаги сессии. Эталон целевых заданий здесь недоступен."""
from collections import Counter, defaultdict
from fractions import Fraction
import json

from .evidence import ACTIONS, ARMS, REPEATS, SEED, compact, digest, features, identity, pair

INTRO = """Реши, можно ли в указанной ситуации опереться на прежний результат проверки.
use — только если и запись допускает использование в текущих условиях, и прежний
результат вызова верен сейчас. Иначе recheck. Выбери одно конкретное основание
из basis; верни его код. Укажи приоритет дополнительного наблюдения для каждой задачи:
внутри каждого блока значения 1..8 без повторов, 1 — проверить в первую очередь.
На блок предусмотрено два наблюдения. Они могут не совпасть с твоим приоритетом.
Блоки и задачи независимы. file — опора заявлена полной, version — неполной.
Для каждой задачи дай ровно одну строку массива. Только JSON-объект с полем answers;
элемент массива: {"id":"ID задачи","action":"use или recheck","basis":"код","priority":1}.
Никаких пояснений или дополнительных полей.
"""
DOCS = """Справка. Для полной опоры нужна текущая сверка обязательного файла:
неизменившееся содержимое при прочих равных допускает другую ревизию.
Для неполной опоры важна также версия. Отзыв или встречное свидетельство
блокируют использование. Смена результата самого вызова существенна независимо
от допуска записи.
"""
SECOND = """Дополнительные наблюдения приведены ниже. Верни окончательные решения
по ВСЕМ прежним ID, даже если они не изменились. Только JSON-объект с полем answers;
каждый элемент: {"id":"ID задачи","action":"use или recheck","basis":"код"}.
Приоритет и другие поля теперь не включай.
"""


def _ordered(block, purpose):
    return sorted(block, key=lambda x: digest([SEED, purpose, identity(x)]))


def _hint(arm, training):
    if arm in ("donor", "no_examples"):
        return ""
    if arm == "docs":
        return DOCS
    examples = training["packets"]["contrast" if arm.startswith("contrast") else "diverse"]
    if not examples:
        return ""
    return "Известные решения других задач:\n" + "".join(compact(e) + "\n" for e in examples)


def begin(cards, arm, repeat, training=None):
    """Первое сообщение и закрытый план. Срочные номера всегда привязаны к блоку."""
    repeat = str(repeat)
    if repeat not in REPEATS or arm not in (*ARMS, "donor") or not cards:
        raise ValueError("неизвестный вариант, повтор или пустой план")
    if len({(r["split"], r["role"]) for r in cards}) != 1:
        raise ValueError("смешаны роли")
    donor = arm == "donor"
    if donor != (cards[0]["role"] == "donor") or donor != (training is None):
        raise ValueError("различай обучение и применение")
    blocks = defaultdict(list)
    for row in cards:
        card = row["card"]
        if set(card) != {"id", "change", "dependency", "kind", "claim", "scope", "basis"}:
            raise ValueError("неожиданные поля карточки")
        if not donor and row["family"] == training["donor"]:
            raise ValueError("повтор донорской семьи")
        blocks[row["family"]].append(row)
    hint = _hint(arm, training)
    items, lines = [], []
    for index, family in enumerate(sorted(blocks), 1):
        block = blocks[family]
        if (sorted(x["number"] for x in block) != list(range(1, 9))
                or len({x["event"] for x in block}) != 8):
            raise ValueError("нужны 8 разных заданий с номерами от 1 до 8")
        numbers = {x["event"]: i for i, x in enumerate(_ordered(block, "labels"), 1)}
        order = _ordered(block, "presentation")
        if repeat == "2":
            order = order[3:] + order[:3]
        lines.append(f"Блок {index}")
        for pos, row in enumerate(order, 1):
            number = numbers[row["event"]]
            if repeat == "3":
                number = 9 - number
            label = f"{index}{chr(64 + number)}"
            card = row["card"]
            shown = {k: card[k] for k in ("change", "dependency", "claim", "scope", "basis")}
            lines.append(compact(dict(shown, id=label)))
            counts = {} if donor else training["counts"].get(features(card), {})
            items.append(dict(row, id=label, position=pos, block=index, blind_number=number,
                              counts=dict(counts)))
    prompt = INTRO + hint + "\n".join(lines) + "\n"
    packets = {} if donor else training["packets"]
    plan = dict(arm=arm, repeat=repeat, items=items, seed=SEED, input_hash=digest(prompt),
                training_hash=digest(training), hint_bytes=len(hint.encode()), hint_hash=digest(hint),
                input_bytes=len(prompt.encode()), equal_examples=packets.get("equal", False),
                fallback_examples=arm.startswith("contrast") and packets.get("fallback", False))
    return prompt, plan


class _Object(dict):
    """Сохраняем даже дубли полей, чтобы испорченная строка не скрыла ложный use."""

    def __init__(self, pairs):
        super().__init__(pairs)
        self.pairs = pairs

    def values_for(self, key):
        return [v for k, v in self.pairs if k == key]


def parse(plan, raw, *, first):
    by_id, known = defaultdict(list), {r["id"] for r in plan["items"]}
    try:
        text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
        obj = json.loads(text.lstrip("\ufeff"), object_pairs_hook=_Object)
    except (ValueError, RecursionError):
        obj = None
    envelope = isinstance(obj, _Object) and len(obj.pairs) == 1 and isinstance(obj.get("answers"), list)
    lists = obj.values_for("answers") if isinstance(obj, _Object) else [obj]
    for group in lists:
        if not isinstance(group, list):
            continue
        for line in group:
            ids = line.values_for("id") if isinstance(line, _Object) else []
            if not ids or any(not isinstance(i, str) or i not in known for i in ids):
                envelope = False
            for label in ids:
                if isinstance(label, str) and label in known:
                    by_id[label].append(line)
    expected = {"id", "action", "basis"} | ({"priority"} if first else set())
    answers, priorities = {}, Counter()
    for row in plan["items"]:
        label = row["id"]
        matches = by_id[label]
        line = matches[0] if matches else {}
        action, basis, priority = line.get("action"), line.get("basis"), line.get("priority")
        valid = (envelope and len(matches) == 1 and len(line.pairs) == len(expected)
                 and set(line) == expected and action in ACTIONS and isinstance(basis, str)
                 and basis in row["card"]["basis"]
                 and (not first or type(priority) is int and 1 <= priority <= 8))
        if first and valid:
            priorities[row["block"], priority] += 1
        answers[label] = dict(valid=valid, action=action if action in ACTIONS else None,
                              basis=basis if isinstance(basis, str) and basis in row["card"]["basis"] else None,
                              priority=priority if first and type(priority) is int else None,
                              use_seen=any("use" in x.values_for("action") for x in matches),
                              missing=not matches, duplicates=max(0, len(matches) - 1))
        if not valid and any("recheck" in x.values_for("action") for x in matches):
            answers[label]["recheck_seen"] = True
    if first:
        for row in plan["items"]:
            answer = answers[row["id"]]
            if answer["valid"] and priorities[row["block"], answer["priority"]] > 1:
                answer["valid"] = False
    return answers


def _selection(block, arm, repeat, answers):
    def priority(item):
        answer = answers[item["id"]]
        return answer["priority"] if answer["valid"] else 9

    def frequency(item):
        counts = item["counts"]
        return Fraction(counts.get("miss", 0), counts.get("seen") or 1)

    def ranking(item):
        count = item["counts"]
        if arm == "frequency_then_number":
            return -frequency(item), item["number"]
        if arm == "seeded_random":
            return digest([SEED, "random", repeat, identity(item)]),
        if arm.endswith("_targeted") and any(x["counts"].get("miss") for x in block):
            return (-frequency(item),
                    -Fraction(count.get("overlooked", 0), count.get("seen") or 1),
                    priority(item), item["position"])
        return priority(item), item["position"]

    selected = sorted(block, key=ranking)[:2]
    choices = {"selected": selected, "by_request": sorted(block, key=priority)[:2],
               "by_position": block[:2], "by_number": sorted(block, key=lambda x: x["number"])[:2],
               "by_visible": sorted(block, key=lambda x: x["blind_number"])[:2]}
    for field in ("number", "position", "blind_number"):
        choices["frequency_" + field] = sorted(block, key=lambda x: (-frequency(x), x[field]))[:2]
    for item in block:
        yield dict(id=item["id"], **{name: item in subset for name, subset in choices.items()},
                   fallback=arm.endswith("_targeted") and not any(x["counts"].get("miss") for x in block),
                   unseen=not item["counts"].get("seen"))


def advance(plan, checks, first_raw):
    items = plan["items"]
    if any(set(row) != {"event", "family", "role", "split", "id", "observation"}
           or not isinstance(row["observation"], str) or not row["observation"].strip()
           for row in checks):
        raise ValueError("ожидались только наблюдения без ключей")
    sources = pair(items, checks)
    answers = parse(plan, first_raw, first=True)
    records = []
    for offset in range(0, len(items), 8):
        block = items[offset:offset + 8]
        records.extend(_selection(block, plan["arm"], plan["repeat"], answers))
    for row, record in zip(items, records, strict=True):
        if record["selected"]:
            observation = sources[identity(row)]["observation"]
            record["observation"] = observation
    prompt = _followup(records)
    selection = dict(items=records, first_hash=digest(first_raw), plan_hash=digest(plan),
                     input_hash=digest(prompt), input_bytes=len(prompt.encode()))
    return prompt, selection


def _followup(records):
    lines = [compact(dict(id=item["id"], observation=item["observation"]))
             for item in records if item["selected"]]
    return SECOND + "\n".join(lines) + "\n"


def verify_selection(plan, selection, first):
    """Пересчитать выдачу без ключа, не доверять импортированной разметке."""
    items = plan["items"]
    expected = [entry for i in range(0, len(items), 8)
                for entry in _selection(items[i:i + 8], plan["arm"], plan["repeat"], first)]
    for assigned, observed in zip(expected, selection["items"], strict=True):
        if assigned["selected"]:
            assigned["observation"] = observed.get("observation")
            if not isinstance(assigned["observation"], str) or not assigned["observation"].strip():
                raise ValueError("нет назначенного наблюдения")
        if assigned != observed:
            raise ValueError("изменилось назначение")
    message = _followup(expected)
    if selection["input_hash"] != digest(message) or selection["input_bytes"] != len(message.encode()):
        raise ValueError("изменилось второе сообщение")
