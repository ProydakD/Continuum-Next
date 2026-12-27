"""Исполняемые локальные потребители проекции. Данные не дают права на применение."""
from copy import deepcopy
from hashlib import sha256
import inspect
import json


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(canonical(value).encode()).hexdigest()


def cell0(fetch):
    return fetch()["items"][0]["value"]


def cell1(fetch):
    return fetch()["items"][1]["value"]


def cell2(fetch):
    return fetch()["items"][2]["value"]


def cell3(fetch):
    return fetch()["items"][3]["value"]


def heading(fetch):
    return str(fetch()["items"][0]["value"]).strip().upper()


def length(fetch):
    return len(str(fetch()["items"][0]["value"]))


def linked(fetch):
    items = fetch()["items"]
    return [items[0]["value"], items[1]["value"]]


def route(fetch):
    odd = len(str(fetch()["items"][1]["value"])) % 2
    slot = 2 if odd else 3
    return fetch(slot=slot)["items"][slot]["value"]


def walk(fetch):
    return [str(item["value"]) for item in fetch()["items"]]


def copy(fetch):
    # dict.copy обходит __getitem__ и get исторической квитанции.
    page = deepcopy(fetch().copy())
    return page["items"][0]["value"]


def wire(fetch):
    return canonical(fetch())


def indirect(page):
    return page["items"][3]["value"]


def alias(fetch):
    return indirect(fetch())


CLIENTS = {fn.__name__: fn for fn in
           (cell0, cell1, cell2, cell3, heading, length, linked, route, walk, copy, wire, alias)}
GRAPH = {"cell0": {0}, "cell1": {1}, "cell2": {2}, "cell3": {3},
         "heading": {0}, "length": {0}, "linked": {0, 1}, "route": {1, 2, 3},
         "walk": set(range(4)), "copy": set(range(4)), "wire": set(range(4)), "alias": {3}}
WHOLE = {"copy", "wire"}
# Формат JSON, точный код клиента и зависимостей входят в квитанцию.
CODE = {name: digest([inspect.getsource(fn), inspect.getsource(indirect), inspect.getsource(canonical)])
        for name, fn in CLIENTS.items()}


class Book(dict):
    """Wildwood 100: только адресные чтения верхнего уровня."""

    def __init__(self, value, reads):
        super().__init__(value)
        self.reads = reads

    def __getitem__(self, key):
        self.reads.add((key,))
        return super().__getitem__(key)

    def get(self, key, default=None):
        self.reads.add((key,))
        return super().get(key, default)

    def __contains__(self, key):
        self.reads.add((key,))
        return super().__contains__(key)


class Slots(list):
    def __init__(self, values, reads):
        super().__init__(values)
        self.reads = reads

    def __getitem__(self, index):
        self.reads.add(("items", index, "value"))
        return super().__getitem__(index)

    def __iter__(self):
        self.reads.add(("items", "*"))
        return super().__iter__()


def execute(name, payload, mode="plain", *, fn=None):
    """Проверяем не только ответ, но и исключение, запросы и запись в локальный приёмник."""
    requests, writes, reads = [], [], set()
    page = payload
    if mode == "receipt100":
        page = Book(payload, reads)
    if mode == "paths":
        if name in WHOLE:
            reads.add(("*",))
        elif "items" in payload:
            page = dict(payload, items=Slots(payload["items"], reads))

    def fetch(**kwargs):
        requests.append(kwargs)
        return page

    try:
        value = (fn or CLIENTS[name])(fetch)
        writes.append([name, digest(value)])
        error = None
    except (TypeError, KeyError, ValueError, IndexError) as exc:
        error, value = [type(exc).__name__, str(exc)], None
    return dict(value=value, requests=requests, writes=writes, error=error), sorted(reads, key=repr)


def diff(old, new, path=()):
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(old.keys() | new.keys()):
            if key not in old or key not in new:
                yield (*path, key)
            else:
                yield from diff(old[key], new[key], (*path, key))
    elif isinstance(old, list) and isinstance(new, list):
        if len(old) != len(new):
            yield (*path, "*")
        for i, (left, right) in enumerate(zip(old, new)):
            yield from diff(left, right, (*path, i))
    elif canonical(old) != canonical(new):
        yield path or ("*",)


def touches(reads, changes):
    return any(all(a == b or a == "*" or b == "*" for a, b in zip(read, change))
               for read in reads for change in changes)


def scope(record, before, conditions):
    return dict(conditions=conditions, version=record["old_sha"], snapshot=digest(before),
                inputs=digest(record["inputs"]), supplier=record["family"])


def capture(payload, origin, mode, baseline):
    receipts, reasons = {}, []
    for name in baseline:
        if name not in CLIENTS:
            reasons.append("unknown_client")
            continue
        observed, paths = execute(name, payload, mode)
        if canonical(observed) != canonical(baseline[name]):
            reasons.append("nontransparent:" + name)
        receipts[name] = dict(client=name, code=CODE[name], origin=origin, reads=paths,
                              observed=observed, whole=("*",) in paths)
    return receipts, reasons


def guard(receipts, origin, *, legacy=False):
    if set(receipts) != set(CLIENTS):
        return "missing_or_unknown_client"
    for name, ticket in receipts.items():
        if ticket["client"] != name or ticket["code"] != CODE[name] or ticket["origin"] != origin:
            return "receipt_scope"
        if not legacy and not ticket["reads"]:
            return "unobserved_access"
    return None
