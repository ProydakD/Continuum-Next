"""Конечная грамматика правок. Компилируются только локальные литералы стенда.

Фрагменты адаптированы к одному входу и выходу; это не checkout и не
приёмка продукта. Предыдущие и текущие квитанции панелей моделируются.
"""
from dataclasses import dataclass
from decimal import Decimal
from itertools import product


@dataclass(frozen=True)
class Case:
    family: str
    symbol: str
    contract: str
    program: str
    slots: dict
    public: tuple
    hidden: tuple
    panels: tuple  # независимые предыдущие релизы, затем текущий; None — нет актуальной копии

    def patches(self):
        edits = {"keep": self.program}
        for keys in product(*self.slots.values()):
            body = self.program
            for (literal, choices), key in zip(self.slots.items(), keys):
                body = body.replace(literal, choices[key])
            if body != self.program:
                edits[" ".join(keys)] = body
        return edits

    def check(self, action, *, hidden=False):
        # Никакой интерполяции cli-аргументов или исполнения файлов читателя.
        subject = self.patches()[action]
        namespace = {"__builtins__": dict(len=len, set=set, bool=bool, int=int, type=type,
                                          all=all, any=any, zip=zip)}
        exec(compile(subject, "<projection>", "exec"), namespace)
        tests = self.hidden if hidden else self.public
        return [dict(args=args, expected=expected, actual=namespace["check"](*args))
                for args, expected in tests]


def passes(results):
    return all(r["actual"] == r["expected"] for r in results)


def trusted_case(family):
    """Диск читателя никогда не определяет исполняемый Python."""
    catalog = training() if family == "dev" else evaluation()
    return next(case for case in catalog if case.family == family)


def reference(family, args):
    """Сверка зафиксированных ожиданий с владельцем семантики в замороженном пакете."""
    from continuum_next import Store, contracts, next_step, openapi, review_scope, search

    if family == "dev":
        try:
            Store._seconds(*args)
            return True
        except ValueError:
            return False
    if family == "transfer":
        entry, modules = args
        return entry in modules and len(modules) <= contracts._MAX_GROUP_MODULES
    if family == "harmless":
        return search.source_spellings(args[0], case_sensitive=True)
    if family == "stale":
        evidence = [dict(id=key, withdrawal=withdrawn, stance="supports", applicability="invalidated")
                    for key, withdrawn in args[0]]
        cause = next_step._warning_observation({}, {"reasons": ["invalidated"]}, evidence)
        return cause and cause["id"]
    if family == "refusal":
        return review_scope.same_target(*(dict(target, kind="branch") for target in args))
    if family == "direct":
        expected, actual = args
        query = search.Query(".".join(expected), None, True, require_match=True)
        return bool(query._qualified_tokens(".".join(actual)))
    if family == "cold":
        kinds, has_integer = args
        node = {"type": kinds}
        if not has_integer:
            node.update(exclusiveMinimum=Decimal(0), exclusiveMaximum=Decimal(1))
        try:
            return openapi._test(node, "required", False, [])[0] == "verified"
        except openapi._Unknown as exc:
            if str(exc) != "empty_domain":
                raise
            return False
    raise ValueError("unexpected projection")


def numbers(start, end):
    return {str(k): str(k) for k in range(start, end)}


def training():
    return [Case(
        "dev", "store.Store._seconds",
        "Принять только целые секунды от 30 до 7200 включительно; bool запрещён.",
        "def check(seconds):\n    return type(seconds) is int and 31 <= seconds <= 7200\n",
        {"31": numbers(28, 33)},
        (((30,), True), ((7200,), True)),
        (((29,), False), ((True,), False), ((7201,), False), ((600,), True)),
        (1, 0, 1, 1),
    )]


def evaluation():
    return [
        Case(
            "transfer", "contracts.preview · проверка группы",
            "В проекции уникальные модули, включая входной. Не пропускать группу без входного. "
            "Для клиента в Ledger доступно 16 ссылок: схема и по одной на каждый модуль кроме входного.",
            'def check(entry, modules):\n    return entry in modules and len(modules) <= 18\n',
            {"18": numbers(13, 19)},
            ((("x", ["x", "y"]), True), (("a", list("abcdefghijklmnopqr")), False)),
            tuple((("a", list("abcdefghijklmnopqr"[:n])), n <= 16) for n in (15, 16, 17))
            + ((("z", ["y"]), False),),
            (2, 1, 2, 2),
        ),
        Case(
            "harmless", "search.source_spellings",
            "После переименования аргумента сохраните приоритет исходного адреса (2), "
            "затем варианта разделителей (1); URL не нормализуйте. Лишние правки не нужны.",
            'def check(address):\n    forms = {address: 2}\n    if "://" not in address:\n'
            '        forms.setdefault(address.replace("\\\\", "/"), 1)\n'
            '        forms.setdefault(address.replace("/", "\\\\"), 1)\n    return forms\n',
            {"2}": {"0": "0}", "1": "1}", "2": "2}"},
             ", 1)": {"0": ", 0)", "1": ", 1)", "2": ", 2)"}},
            ((("src/new",), {"src/new": 2, "src\\new": 1}),),
            ((("file://lab/a",), {"file://lab/a": 2}), (("x",), {"x": 2}),
             (("dir\\sub",), {"dir\\sub": 2, "dir/sub": 1})),
            (1, 1, 0, 0),
        ),
        Case(
            "stale", "next_step._warning_observation · выбор причины",
            "После проверки объяснений оставьте id лишь единственного неотозванного объяснения. "
            "Для неоднозначной причины не указывайте id. withdrawal: признак отзыва.",
            'def check(evidence):\n    matches = [key for key, withdrawal in evidence if not withdrawal]\n'
            '    return matches[0] if len(matches) >= 1 else None\n',
            {">= 1": {"eq": "== 1", "ge": ">= 1", "gt": "> 1", "many": ">= 2"}},
            ((([["a", False], ["b", True]],), "a"), (([["a", False], ["b", False]],), None)),
            ((([],), None), (([["a", True]],), None), (([["b", True], ["a", False]],), "a"),
             (([["a", False], ["b", False], ["c", False]],), None)),
            (0, 1, 1, 0),
        ),
        Case(
            "refusal", "review_scope.same_target · старый журнал ветки",
            "Для записей прежней версии без birth совместимость проверяется по всем "
            "остальным полям. Обе записи описывают ветки.",
            'def check(scope, current):\n    return scope == {key: value for key, value in current.items() '
            'if key != "birth"}\n',
            {'"birth"': {s: f'"{s}"' for s in ("birth", "commit", "epoch")}},
            ((({"epoch": 5}, {"epoch": 5, "birth": 24}), True),),
            ((({"epoch": 5}, {"epoch": 6, "birth": 24}), False),),
            (2, 1, 2, None),
        ),
        Case(
            "direct", "search.Query._qualified_tokens · сопоставление сегментов",
            "Для уже нормализованных пар сегментов квалифицированного имени подтвердить "
            "совпадение всех сегментов без учёта регистра. Обе последовательности непусты.",
            "def check(expected, actual):\n    return len(actual) == len(expected) and any(\n"
            "        a.casefold() == b.casefold() for a, b in zip(expected, actual))\n",
            {"any(": {"all": "all(", "any": "any("}, "== len": {"eq": "== len", "le": "<= len"}},
            (((["Pkg", "run"], ["pkg", "run"]), True), ((["pkg", "run"], ["lib", "run"]), False)),
            (((["P", "go"], ["p"]), False), ((["P", "go"], ["p", "log"]), False)),
            (0, 2, 0, 1),
        ),
        Case(
            "cold", "openapi._test · ветка integer (49c286b)",
            "В OpenAPI 3.1 без enum после проверки границ для integer сохраните остальные "
            "допустимые типы. В этой ветке number отсутствует. Верните, осталась ли непустая область.",
            'def check(kinds, has_integer):\n    types = set(kinds)\n'
            '    if "integer" in types and "number" not in types and not has_integer:\n'
            '        return False\n    return bool(types)\n',
            {"return False": {"empty": "return False", "pass": "pass",
                              "drop": 'types.remove("integer")', "clear": "types.clear()"}},
            (((["integer", "null"], False), True), ((["integer"], True), True)),
            (((["integer"], False), False), ((["string", "integer"], False), True),
             ((["boolean"], False), True), ((["integer", "boolean"], True), True)),
            (2,),
        ),
    ]
