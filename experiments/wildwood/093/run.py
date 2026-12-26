"""Внешний эталон из первой линии: факт касания, не корректность правки."""
import ast
from collections import Counter
import string
import subprocess

from experiments.wildwood.panel import compare

TIP = "e80a19d45e7eb390ac9c3c0a2fac820bc17e980e"


def git(*args):
    return subprocess.check_output(["git", *args], encoding="utf-8")


log = git("log", "--no-merges", "--format=%x1e%H %s", "--name-only",
          TIP, "--", "continuum_next", "tests")
rows = []
for item in log.split("\x1e")[1:]:
    header, *files = item.splitlines()
    modules = [p for p in files if p.startswith("continuum_next/") and p.endswith(".py")
               and not p.endswith("/__init__.py")]
    if len(modules) == 1 and any(p.startswith("tests/") and p.endswith(".py") for p in files):
        sha, message = header.split(" ", 1)
        rows.append((sha, message.split(": ", 1)[-1], modules[0]))
    if len(rows) == 16:
        break
assert len(rows) == 16
cut = git("rev-parse", rows[-1][0] + "^").strip()
counts = Counter(git("log", "-30", "--no-merges", "--format=", "--name-only",
                     cut, "--", "continuum_next").splitlines())
known = set(git("ls-tree", "-r", "--name-only", cut, "--", "continuum_next").splitlines())
labels = dict(zip(sorted({m for _, _, m in rows}), string.ascii_uppercase))
portraits = []
for module, code in labels.items():
    names = set()
    if module in known:
        tree = ast.parse(git("show", cut + ":" + module))
        names = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    portraits.append(" ".join([code, *sorted(names, key=lambda x: (-len(x), x))[:5]]))
task = "Угадай единственный изменённый модуль продукта по каждому заголовку Git, не считая номера версии. " \
       "Ответ только 16 заглавных латинских букв подряд по порядку, повторы разрешены.\n"
task += " ".join(f"{letter}={mod.split('/')[-1]}" for mod, letter in labels.items()) + "\n"
task += "\n".join(f"{i}. {row[1]}" for i, row in enumerate(rows, 1))
notes = {"a": "Частоты в 30 предшествующих коммитах: " +
              " ".join(f"{code}:{counts[m]}" for m, code in labels.items()),
         "b": "Длинные имена функций до всей серии:\n" + "\n".join(portraits)}
compare(__file__, task, notes, "".join(labels[m] for _, _, m in rows), positive=None,
        details={"cut": cut, "revisions": [r[0] for r in rows]})
