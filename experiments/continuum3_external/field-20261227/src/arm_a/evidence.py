"""Отбор четырёх примеров и частоты ошибок только по открытым донорам."""
from collections import Counter, defaultdict
from itertools import combinations
import hashlib
import json

ARMS = ("diverse_self", "diverse_targeted", "contrast_self", "contrast_targeted",
        "no_examples", "docs", "frequency_then_number", "seeded_random")
CANDIDATE = "contrast_targeted"
REPEATS = ("1", "2", "3")
SEED = 27420261227
ACTIONS = ("use", "recheck")


def compact(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    if not isinstance(value, bytes):
        value = (value if isinstance(value, str) else compact(value)).encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def identity(row):
    return row["family"], row["event"]


def pair(cards, other):
    """Связь по исходным идентификаторам, никогда не по позиции."""
    table = {identity(row): row for row in other}
    if not cards or len(cards) != len(table) or len(other) != len(table):
        raise ValueError("изменился состав или повторились строки")
    if set(table) != {identity(row) for row in cards}:
        raise ValueError("несовпадающие задания")
    for row in cards:
        target = table[identity(row)]
        if (row["card"]["id"] != target["id"] or row["split"] != target["split"]
                or row["role"] != target["role"]):
            raise ValueError("несовпадающие версии карточки")
    return table


def target_action(card, target):
    store, client = target["store"], target["client"]
    if store not in ACTIONS or client not in ACTIONS:
        raise ValueError("ожидались оба независимых эталона")
    answer = "use" if store == client == "use" else "recheck"
    if (answer != target["action"] or target["disagreement"] is not (store != client)
            or not target["basis"] or not set(target["basis"]) <= set(card["basis"])):
        raise ValueError("некорректный эталон действия или основания")
    return answer


def features(card):
    return compact([card["kind"], card["dependency"]])


def _same_edge(low, high):
    """Проверяем видимое отличие опоры, не полагаясь только на подписи автора квадрата."""
    a, b = low["card"], high["card"]
    if identity(low) != identity(high) or any(
            a[k] != b[k] for k in ("claim", "change", "dependency", "kind", "basis")):
        return False
    source, target = low["factor"], high["factor"]
    text = a["scope"]
    return any(text[:i] + target + text[i + len(source):] == b["scope"]
               for i in range(len(text)) if text.startswith(source, i))


def _contrast(rows):
    # Не склеиваем концы ребра из разных квадратов/условий (Tide 126).
    groups = defaultdict(list)
    for row in rows:
        groups[row["square"], row["condition"]].append(row)
    edges = defaultdict(list)
    for (square, condition), group in groups.items():
        if len(group) != 2 or group[0]["factor"] == group[1]["factor"]:
            continue
        low, high = sorted(group, key=lambda x: x["factor"])
        if low["outcome"] == high["outcome"] or not _same_edge(low, high):
            continue
        edges[square, low["factor"], high["factor"]].append((low, high))
    for options in edges.values():
        for left, right in combinations(options, 2):
            if left[0]["outcome"] != right[0]["outcome"]:
                return left + right
    return ()


def _distance(group):
    return sum(a[k] != b[k] for a, b in combinations(group, 2)
               for k in ("square", "condition", "factor"))


def tutorials(cards, key):
    if not cards and not key:
        return {"contrast": [], "diverse": [], "fallback": True, "equal": True}
    # Это разные пробы в одном переходе. Один event здесь не равен одной пробе.
    answers = {r["id"]: r for r in key}
    if (len(answers) != len(key) or len(cards) != len(key)
            or set(answers) != {r["card"]["id"] for r in cards}):
        raise ValueError("нарушена парность проб")

    def coordinates(r):
        return r["square"], r["condition"], r["factor"]

    if len(set(map(coordinates, cards))) != len(cards):
        raise ValueError("повторная проба в квадрате")
    rows = []
    for row in sorted(cards, key=coordinates):
        card = row["card"]
        target = answers[card["id"]]
        if any(row[k] != target[k] for k in ("family", "event", "role", "split", "square", "condition", "factor")):
            raise ValueError("несовпадающие координаты проб")
        visible = {k: card[k] for k in ("change", "dependency", "claim", "scope")}
        rows.append(dict(row, visible=visible, outcome=target_action(card, target)))
    groups = (g for g in combinations(rows, 4) if sum(r["outcome"] == "use" for r in g) == 2)
    diverse = max(groups, key=_distance, default=())
    contrast = _contrast(rows)

    def packet(group):
        return sorted([dict(row["visible"], action=row["outcome"]) for row in group], key=compact)

    a, b = packet(contrast or diverse), packet(diverse)
    return dict(contrast=a, diverse=b, fallback=not bool(contrast), equal=a == b,
                contrast_refs=[r["card"]["id"] for r in contrast], diverse_refs=[r["card"]["id"] for r in diverse],
                contrast_distance=_distance(contrast), diverse_distance=_distance(diverse))


def fit(cards, key, donor_rows, contrast_cards=None, contrast_key=None):
    """Учим только по наблюдаемым первичным ответам; пропуски не трактуем как ошибки класса."""
    contrast_cards = contrast_cards or []
    families = {r["family"] for r in cards}
    if len(families) != 1 or any(r["split"] != "dev" or r["role"] != "donor"
                                or r["family"] not in families for r in [*cards, *contrast_cards]):
        raise ValueError("только донорская разработка")
    answers = pair(cards, key)
    if {c["card"]["id"] for c in cards} & {c["card"]["id"] for c in contrast_cards}:
        raise ValueError("учебный контраст совпал с донорским заданием")
    packets = tutorials(contrast_cards, contrast_key)
    expected = {(identity(r), rep) for r in cards for rep in REPEATS}
    sessions = {}
    counts = defaultdict(Counter)
    for row in donor_rows:
        pair_id, rep = identity(row), row["repeat"]
        if (row["arm"] != "donor" or row["split"] != "dev" or (pair_id, rep) not in expected
                or sessions.setdefault(rep, row["session_id"]) != row["session_id"]):
            raise ValueError("посторонний или повторный донорский ответ")
        expected.remove((pair_id, rep))
        answer = answers[pair_id]
        card = next(c["card"] for c in cards if identity(c) == pair_id)
        if row["role"] != "donor" or row["card"] != card or row["truth"] != answer:
            raise ValueError("изменились данные обучения")
        truth = target_action(card, answer)
        counter = counts[features(card)]
        first = row["first"]
        if first["valid"]:
            miss = first["action"] != truth or first["basis"] not in answer["basis"]
            counter["seen"] += 1
            counter["miss"] += int(miss)
            counter["overlooked"] += int(miss and first["priority"] > 2)
        else:
            counter["invalid"] += 1
    if expected or len(set(sessions.values())) != len(REPEATS):
        raise ValueError("нет трёх отдельных донорских попыток")
    return dict(donor=next(iter(families)), counts=dict(counts), packets=packets,
                sessions=sessions, examples_source_hash=digest([contrast_cards, contrast_key]),
                donor_hash=digest([cards, key, donor_rows]))
