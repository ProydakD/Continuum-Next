import argparse
import ast
import json
from pathlib import Path

from continuum_next.cli import parser


def module(name):
    return ast.parse(Path(f"continuum_next/{name}.py").read_text("utf-8"))


def wires(node):
    for call in ast.walk(node):
        if not isinstance(call, ast.Call):
            continue
        for kw in call.keywords:
            v = kw.value
            inverted = isinstance(v, ast.UnaryOp) and isinstance(v.op, ast.Not)
            yield (getattr(call.func, "attr", None), kw.arg), ast.unparse(v.operand if inverted else v), inverted


pairs = {"no_archive": "include_archive", "ignore_case": "case_sensitive"}
cli = list(wires(module("cli")))
commands = next(a.choices for a in parser()._actions if isinstance(a, argparse._SubParsersAction))
observed = []
for fn in ast.walk(module("mcp_server")):
    if not isinstance(fn, ast.FunctionDef) or not fn.name.startswith("continuum_"):
        continue
    name = fn.name[10:].replace("_", "-")
    if name not in commands:
        continue
    defaults = {arg.arg: value.value for arg, value in zip(reversed(fn.args.args), reversed(fn.args.defaults))
                if isinstance(value, ast.Constant) and type(value.value) is bool}
    for action in commands[name]._actions:
        x = action.dest
        y = pairs.get(x, x)
        if type(action.default) is not bool or y not in defaults:
            continue
        signs = {i != j for a, raw, i in cli if raw == "args." + x
                 for b, dest, j in wires(fn) if dest == y and a == b and a[0] and a[1]}
        if len(signs) == 1:
            observed.append((name, x, next(iter(signs)), action.default != defaults[y]))
print(json.dumps(dict(observed=observed, copied_errors=sum(s for _, _, s, _ in observed),
                      default_errors=sum(s != d for _, _, s, d in observed),
                      prefix_errors=sum(s != x.startswith(("no_", "ignore_")) for _, x, s, _ in observed))))
