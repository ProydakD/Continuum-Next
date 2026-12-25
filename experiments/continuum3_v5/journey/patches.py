"""Исполняются только локальный шаблон и проверенные целочисленные параметры."""

from difflib import unified_diff
from hashlib import sha256

from . import judge
from .common import HERE, check, node, write


def render(rule):
    check(set(rule) == {"mainMax", "isleMax", "kmUnit"} and all(
        type(n) is int and 0 < n <= 2**53 - 1 for n in rule.values()), "invalid JavaScript integer")
    original = (HERE / "tariff.cjs").read_text("utf-8")
    initial = '{"mainMax":500,"isleMax":500,"kmUnit":5}'
    check(original.count(initial) == 1, "unexpected JS baseline")
    updated = '{"mainMax":%d,"isleMax":%d,"kmUnit":%d}' % (
        rule["mainMax"], rule["isleMax"], rule["kmUnit"])
    return original, original.replace(initial, updated)


def patch(root, proposal, local):
    reason = judge.certify_patch(proposal, local)
    result = dict(admitted=False, reason=reason, grid=None)
    if reason not in ("admit", "wrong_tariff"):
        return result
    try:
        original, modified = render(proposal["rule"])
    except ValueError:
        result.update(reason="invalid_integer")
        return result
    target = root / "tariff.cjs"
    delta = unified_diff(original.splitlines(True), modified.splitlines(True),
                         fromfile="a/tariff.cjs", tofile="b/tariff.cjs")
    write(target, modified.encode())
    write(root / "tariff.patch", "".join(delta).encode())
    grid = judge.grid_result(node("grid.cjs", str(target.resolve())))
    result.update(admitted=reason == "admit" and grid["failed"] == 0,
                  grid=grid, sha256=sha256(target.read_bytes()).hexdigest())
    return result
