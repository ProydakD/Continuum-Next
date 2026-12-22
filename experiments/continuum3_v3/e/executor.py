"""Исполнитель E: замкнутый DSL и проверяемый повтор плана refund."""
from __future__ import annotations

from copy import deepcopy
from math import isfinite
from time import perf_counter_ns


DSL_VERSION = "e/2"
_TYPES = {int: "int", bool: "bool", str: "str"}
_SIGNATURES = {
    "add": ("int", "int"), "sub": ("int", "int"), "mul": ("int", "int"),
    "max": ("int", "int"), "round_half_up": ("int", "int"), "gt": ("int", "int"),
    "and": ("bool", "bool"), "not": ("bool",), "parse_int": ("str",),
    "format_int": ("int",), "eq": (None, None), "if": ("bool", None, None),
}


class Recheck(ValueError):
    def __init__(self, reason: str, source: str = "expression"):
        super().__init__(reason, source)
        self.reason = reason
        self.source = source


def _require(ok, reason, source="expression"):
    if not ok:
        raise Recheck(reason, source)


def _count(stats, key, amount):
    if stats is not None:
        stats[key] = stats.get(key, 0) + amount


def _text(value, limit=256):
    if type(value) is not str or len(value) > limit:
        return False
    try:
        return len(value.encode("utf-8")) <= limit
    except UnicodeError:
        return False


def _type(value, source="expression"):
    kind = _TYPES.get(type(value))
    _require(kind is not None, "invalid_type", source)
    if kind == "int":
        _require(value.bit_length() <= 256, "integer_limit", source)
    if kind == "str":
        _require(_text(value), "string_limit", source)
    return kind


def _arguments(args, types):
    _require(type(types) is dict and type(args) is dict and len(types) <= 64
             and len(args) <= 64, "argument_limit", "args")
    for name in types:
        _require(_text(name, 128) and name, "invalid_name", "args")
        _require(name in args, "missing_argument", name)
        _require(_type(args[name], name) == types[name], "type_mismatch", name)
    _require(len(types) == len(args), "extra_argument", "args")


def _apply(op, x, y=None, z=None):
    match op:
        case "add": return x + y
        case "sub": return x - y
        case "mul": return x * y
        case "max": return max(x, y)
        case "gt": return x > y
        case "eq": return x == y
        case "and": return x and y
        case "not": return not x
        case "if": return y if x else z
        case "round_half_up":
            _require(y > 0, "invalid_divisor")
            q, r = divmod(abs(x), y)
            return (q + int(2 * r >= y)) * (-1 if x < 0 else 1)
        case "parse_int":
            _require(x.isascii() and x.isdecimal() and (len(x) == 1 or x[0] != "0"), "invalid_decimal")
            return int(x)
        case "format_int":
            _require(x >= 0, "negative_decimal")
            return str(x)
    raise Recheck("unknown_operation")


def evaluate(expr, args: dict, types: dict, *, stats=None) -> int | bool | str:
    """Проверить весь AST. В if вычислять только выбранную ветвь; and строгий."""
    started = perf_counter_ns()
    visited = 0
    path = set()

    def visit(node, live=True):
        nonlocal visited
        visited += 1
        _require(visited <= 1024 and len(path) < 32, "expression_limit")
        if type(node) in (int, bool):
            return _type(node), node
        _require(type(node) is list and node and _text(node[0], 32), "invalid_node")
        _require(id(node) not in path, "cycle")
        op = node[0]
        if op == "arg":
            _require(len(node) == 2 and _text(node[1], 128) and node[1], "invalid_name")
            _require(node[1] in args, "missing_argument", node[1])
            return types[node[1]], args[node[1]]
        _require(op in _SIGNATURES, "unknown_operation")
        signature = _SIGNATURES[op]
        _require(len(node) == len(signature) + 1, "wrong_arity")
        path.add(id(node))
        kinds, values = [], []
        for index, expected in enumerate(signature):
            active = live
            if op == "if" and index:
                active = live and (values[0] if index == 1 else not values[0])
            kind, value = visit(node[index + 1], active)
            _require(expected is None or expected == kind, "type_mismatch")
            kinds.append(kind)
            values.append(value)
        path.remove(id(node))
        if op in ("if", "eq"):
            _require(kinds[-1] == kinds[-2], "type_mismatch")
        if not live:
            if op in ("eq", "gt", "and", "not"):
                return "bool", None
            if op == "if":
                return kinds[-1], None
            return ("str" if op == "format_int" else "int"), None
        result = _apply(op, *values)
        return _type(result), result

    try:
        _arguments(args, types)
        return visit(expr)[1]
    finally:
        _count(stats, "interpret_ns", perf_counter_ns() - started)
        _count(stats, "operations", visited)


_IDS = ("A", "B", "C")
_CONTEXT = ("project_version", "environment", "checkout")
_PARENTS = {"A": [], "B": [], "C": ["A", "B"]}
_REVISIONS = {"revision", "rule_revision", "claim_revision", "evidence_revision"}
_REF_FIELDS = _REVISIONS | {"task_id", "head", "rule_id", "rule_head", "claim_id", "evidence_ids"}
_NODE_FIELDS = {"scope", "ref", "value", "action", "requires", "rule_action", "origin_action", "reasons"}


def _object(value):
    return value if type(value) is dict else {}


def _same(actual, expected):
    """В частности, 1, 1.0 и true — разные значения в плане и в ссылке."""
    if type(actual) is not type(expected):
        return False
    if type(expected) is dict:
        return actual.keys() == expected.keys() and all(_same(actual[k], v) for k, v in expected.items())
    if type(expected) is list:
        return len(actual) == len(expected) and all(_same(x, y) for x, y in zip(actual, expected))
    return actual == expected


def _proof(key, node):
    return dict(id=key, scope=node.get("scope"), ref=node.get("ref"))


def _usable(node):
    return (all(node.get(k) == "use" for k in ("action", "rule_action", "origin_action"))
            and node.get("reasons") == [])


def refund_plan(snapshot, *, ids=_IDS, args):
    """Зафиксировать именно предъявленный выбор. Не искать замен отсутствующей записи."""
    snapshot = _object(snapshot)
    nodes = _object(snapshot.get("nodes"))
    chosen = list(ids) if type(ids) in (tuple, list) else ids
    plan = {key: snapshot.get(key) for key in _CONTEXT}
    plan.update(dsl=DSL_VERSION, ids=chosen, args=args, basis=[], values=[])
    if type(chosen) is list and len(chosen) <= 64:
        for key in chosen:
            row = _object(nodes.get(key)) if _text(key, 128) else {}
            plan["basis"].append(_proof(key, row))
            ready = _usable(row) and key in _IDS and row.get("requires") == _PARENTS[key]
            plan["values"].append(row.get("value") if ready else None)
    return deepcopy(plan)


def _validate_plan(plan, expected_args):
    _require(plan.keys() == {*_CONTEXT, "dsl", "ids", "args", "basis", "values"}
             and plan["dsl"] == DSL_VERSION, "invalid_plan", "plan")
    _require(_same(plan["ids"], list(_IDS)), "wrong_selection", "ids")
    for key in ("basis", "values"):
        _require(type(plan[key]) is list and len(plan[key]) == len(_IDS), "incomplete_plan", key)
    args = plan["args"]
    _require(type(args) is dict and args.keys() == {"quantity", "price"}, "wrong_arguments", "args")
    for key, value in args.items():
        kind = _type(value, key)
        _require(kind == "int" or (key == "quantity" and kind == "str"), "type_mismatch", key)
        if kind == "int":
            _require(value >= 0, "negative_argument", key)
        if expected_args is not None:
            _require(_same(value, _object(expected_args).get(key)), "argument_mismatch", key)
    if expected_args is not None:
        _require(_same(args, expected_args), "argument_mismatch", "args")


def _cycle(nodes, key, path=()):
    if key in path:
        return True
    deps = _object(nodes.get(key)).get("requires")
    return (type(deps) is list and len(deps) <= len(_IDS)
            and any(k in _IDS and _cycle(nodes, k, (*path, key)) for k in deps))


def _digest(value):
    return _text(value, 64) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _verify_node(nodes, key):
    raw = nodes.get(key)
    node = _object(raw)
    _require(type(raw) is not list, "ambiguous", key)
    _require(node.keys() == _NODE_FIELDS, "missing_or_unknown_fields", key)
    _require(_usable(node), "excluded" if node["action"] == "exclude" else "not_usable", key)
    _require(not _cycle(nodes, key), "cycle", key)
    _require(_same(node["requires"], _PARENTS[key]), "wrong_dependencies", key)
    scope, ref = _object(node["scope"]), _object(node["ref"])
    _require(scope.keys() == {"source", "project", "version", "environment"}
             and scope["project"] == "refund-lab" and scope["source"] == key
             and scope["environment"] == "prod" and _digest(scope["version"]), "wrong_scope", key)
    # ID выдаёт журнал. После новой проверки он не обязан совпадать с именем
    # первой записи. Точное совпадение со снимком дважды проверяет _check_basis.
    ids = ref.get("evidence_ids")
    _require(ref.keys() == _REF_FIELDS and ref["claim_id"] == key
             and type(ids) is list and len(ids) == 1 and _text(ids[0], 128)
             and ids[0] and ids[0] == ids[0].strip()
             and all(type(ref[k]) is int and ref[k] > 0 and ref[k].bit_length() <= 63 for k in _REVISIONS)
             and all(_text(ref[k], 128) and ref[k] for k in ("task_id", "rule_id"))
             and ref["task_id"] != ref["rule_id"]
             and _digest(ref["head"]) and _digest(ref["rule_head"]), "wrong_reference", key)
    for alias, other in nodes.items():
        if alias != key and _object(other).get("action") == "use":
            candidate = _object(other.get("scope"))
            _require(any(candidate.get(k) != scope[k] for k in ("source", "project", "environment")),
                     "ambiguous", key)
            other_ref = _object(other.get("ref"))
            _require(all(other_ref.get(k) != ref[k] for k in ("task_id", "rule_id")), "ambiguous", key)
    value = _object(node["value"])
    if key == "A":
        _require(value in ({"format": "int"}, {"format": "str"}), "unknown_format", key)
    elif key == "B":
        _require(value.keys() == {"divisor"} and type(value["divisor"]) is int
                 and 0 < value["divisor"] < 2**256, "invalid_divisor", key)
    else:
        _require(value == {"op": "refund"}, "unknown_operation", key)
    return node


def _check_basis(plan, snapshot):
    _require(type(snapshot) is dict and type(snapshot.get("nodes")) is dict
             and len(snapshot["nodes"]) <= 64 and _digest(snapshot.get("anchor")), "invalid_snapshot", "snapshot")
    _require(all(_text(snapshot.get(k), 128) and snapshot[k] and snapshot[k] == plan[k] for k in _CONTEXT)
             and snapshot["project_version"] == "p1" and snapshot["environment"] == "prod",
             "context_changed", "snapshot")
    nodes = snapshot["nodes"]
    failures = {}
    for i, key in enumerate(_IDS):
        try:
            node = _verify_node(nodes, key)
            _require(_same(plan["basis"][i], _proof(key, node)), "reference_changed", key)
            _require(_same(plan["values"][i], node["value"]), "value_changed", key)
        except Recheck as failure:
            failures[key] = failure.reason
    # Не запрашиваем производную C до её независимых предпосылок.
    if "A" in failures or "B" in failures:
        failures.pop("C", None)
    return failures


def _refund(plan, stats):
    quantity_format = plan["values"][0]["format"]
    divisor = plan["values"][1]["divisor"]
    quantity = ["arg", "quantity"]
    if quantity_format == "str":
        quantity = ["parse_int", quantity]
    expr = ["mul", quantity, ["round_half_up", ["arg", "price"], divisor]]
    try:
        return evaluate(expr, plan["args"], {"quantity": quantity_format, "price": "int"}, stats=stats)
    except Recheck as exc:
        if exc.reason == "invalid_decimal":
            raise Recheck(exc.reason, "quantity") from exc
        raise


def _check_current(plan, read, stats):
    started = perf_counter_ns()
    try:
        snapshot = read()
    except Exception as exc:
        # На границе внешнего адаптера сбой чтения не равен обоснованному отказу.
        raise Recheck("read_error", "snapshot") from exc
    finally:
        _count(stats, "reads", 1)
        _count(stats, "read_ns", perf_counter_ns() - started)
    started = perf_counter_ns()
    try:
        return _check_basis(plan, snapshot)
    finally:
        _count(stats, "bind_ns", perf_counter_ns() - started)


def _echo_args(plan):
    # Не переносим в ответ посторонние поля, вложенные объекты и не-JSON числа.
    args = _object(plan.get("args"))
    if not args.keys() <= {"quantity", "price"}:
        return {}
    for value in args.values():
        if type(value) is float and isfinite(value):
            continue
        try:
            _type(value)
        except Recheck:
            return {}
    return args


def _result(plan, stats, phase, *, value=None, errors=None, preserve=False):
    started = perf_counter_ns()
    errors = errors or {}
    reason = next(iter(errors.values()), "")
    kept = []
    if preserve:
        kept = [plan["basis"][i] for i, key in enumerate(("A", "B")) if key not in errors]
    result = dict(action="RECHECK" if errors else "ANSWER", type=None if errors else "int",
                  value=None if errors else value, args=_echo_args(plan),
                  basis=[] if errors else plan["basis"], preserved=kept,
                  requested=list(errors), next_source=next(iter(errors), ""), reason=reason,
                  technical=reason in ("read_error", "invalid_snapshot"), phase=phase)
    result = deepcopy(result)
    _count(stats, "proof_ns", perf_counter_ns() - started)
    return result


def execute(plan, read, *, expected_args=None, stats=None):
    """Два независимых чтения: перед вычислением и непосредственно перед принятием."""
    for key in ("reads", "read_ns", "operations", "interpret_ns", "bind_ns", "proof_ns"):
        _count(stats, key, 0)
    phase = "selection"
    plan = _object(plan)
    try:
        started = perf_counter_ns()
        try:
            _validate_plan(plan, expected_args)
            plan = deepcopy(plan)
        finally:
            _count(stats, "bind_ns", perf_counter_ns() - started)
        phase = "before"
        failures = _check_current(plan, read, stats)
        if failures:
            return _result(plan, stats, phase, errors=failures, preserve=True)
        phase = "compute"
        value = _refund(plan, stats)
        phase = "after"
        failures = _check_current(plan, read, stats)
        if failures:
            return _result(plan, stats, phase, errors=failures, preserve=True)
        return _result(plan, stats, "accepted", value=value)
    except Recheck as exc:
        return _result(plan, stats, phase, errors={exc.source: exc.reason})
