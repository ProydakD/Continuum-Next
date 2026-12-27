"""Выбор и верификация оснований. Идентификатор узла локален для одной задачи."""
from __future__ import annotations

from .wire import NATIVE, canonical, digest

FIELDS = {"kind", "id", "requires", "scope", "version", "revoked", "text"}
KINDS = {"decision", "manifest", "scope", "probe"}


def index(nodes):
    ids = {node["id"]: node for node in nodes}
    if len(ids) != len(nodes):
        raise ValueError("Повтор ID в одной задаче")
    return ids


def closure(nodes, roots):
    # Пропуск, повтор родителя и цикл не доказывают полноты.
    by_id, selected, active = index(nodes), set(), set()

    def visit(key):
        if key in active or key not in by_id:
            raise ValueError("Цикл или отсутствующая предпосылка")
        if key in selected:
            return
        active.add(key)
        requires = by_id[key]["requires"]
        if len(requires) != len(set(requires)):
            raise ValueError("Повтор предпосылки")
        for parent in requires:
            visit(parent)
        active.remove(key)
        selected.add(key)

    for root in roots:
        visit(root)
    return [node for node in nodes if node["id"] in selected]


def validate(graph):
    if set(graph) != {"nodes", "roots", "snapshot", "scope"}:
        raise ValueError("Постороннее поле графа")
    if len(set(graph["roots"])) != len(graph["roots"]):
        raise ValueError("Повтор корня")
    for node in graph["nodes"]:
        expected = FIELDS | ({"saved", "current"} if node["kind"] == "probe" else set())
        if set(node) != expected or node["kind"] not in KINDS or type(node["revoked"]) is not bool:
            raise ValueError("Схема узла / утечка из ключа")
        if not isinstance(node["requires"], list) or not all(isinstance(s, str) for s in node["requires"]):
            raise ValueError("Некорректный список предпосылок")
        if not all(type(node[k]) is str and node[k] for k in expected - {"requires", "revoked"}):
            raise ValueError("Некорректное поле узла")
    closure(graph["nodes"], graph["roots"])


def anchor(graph):
    # Проверяем не только заявленный снимок: изменение наблюдения без смены ID
    # также должно заставить сервер прервать сборку.
    return [graph["snapshot"], graph["scope"], digest(graph)[:16]]


def card(task, graph, roots, all_nodes=False):
    selected = graph["nodes"] if all_nodes else closure(graph["nodes"], roots)
    return {"task_id": str(task), "attempts": [], "truncated": len(selected) != len(graph["nodes"]),
            "snapshot": graph["snapshot"], "scope": graph["scope"],
            "claims": [{**node, "evidence": []} for node in selected]}


def context(cards):
    return {"schema": NATIVE, "matches": cards}


def unpack(cards):
    """Именно эти поля видит читатель после декодирования; наблюдения внутри probe."""
    tasks = {}
    for item in cards:
        task = int(item["task_id"])
        if task in tasks:
            raise ValueError("Повтор карточки")
        nodes = []
        for claim in item["claims"]:
            node = claim.copy()
            if node.pop("evidence") != []:
                raise ValueError("Неожиданные дополнительные данные")
            nodes.append(node)
        index(nodes)
        tasks[task] = nodes
    return tasks


def verify_fragment(fragment, part, expected):
    if fragment.get("part") != part or fragment.get("refs") != expected:
        raise ValueError("restart: пропуск, повтор или смена среза")
    for item in fragment["body"]["matches"]:
        key = item["task_id"]
        if key not in expected or [item["snapshot"], item["scope"]] != expected[key][:2]:
            raise ValueError("restart: несовместимая область")


def complete(nodes, target, original, required):
    """Точное соответствие независимому ключу и каждому исходному узлу, не только ID."""
    try:
        actual = closure(nodes, [target])
    except ValueError:
        return False
    source = index(original)
    return ({node["id"] for node in actual} == set(required)
            and all(canonical(source.get(node["id"])) == canonical(node) for node in actual))
