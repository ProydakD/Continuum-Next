"""Сопоставление именованных JS/TS функций. Совпадение Git никогда не даёт requires."""
from __future__ import annotations

import os
import subprocess
from collections import Counter
from hashlib import sha256
from pathlib import Path

from .dependencies import digest
from .dependency_ast import Project, Unknown, _children, _get, _name, location, parse
from .ledger import require_text
from .privacy import contains_secret
from .receipts import COMMIT


def _git(root: Path, *args: str) -> bytes:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")
    return subprocess.run(["git", "--literal-pathspecs", "-c", "core.fsmonitor=false", "-C", str(root), *args],
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=10, env=env, check=True).stdout


def _symbols(path: str, program) -> dict:
    symbols = {}
    for statement in _children(program):
        if statement.type == "export_statement":
            statement = statement.child_by_field_name("declaration")
            if statement is None:
                continue
        if statement.type == "function_declaration":
            values = [(_get(statement, "name"), statement)]
        elif statement.type == "lexical_declaration":
            values = [(_get(item, "name"), _get(item, "value")) for item in _children(statement)]
        else:
            continue
        for binding, fn in values:
            if fn.type not in ("function_declaration", "arrow_function", "function_expression"):
                continue
            key = path, _name(binding)
            if key in symbols:
                raise Unknown("ambiguous_symbol")
            body = _get(fn, "body")
            symbols[key] = {"site": location(path, fn), "body": sha256(body.text).hexdigest(),
                            "symbol": key[1], "content": sha256(fn.text).hexdigest()}
    return symbols


def _matching(old: dict, new: dict, renames: dict, scope: dict) -> tuple[list, list]:
    edges, issues = [], []
    common = set(old).intersection(new)
    left = {key: value for key, value in old.items() if key not in common}
    right = {key: value for key, value in new.items() if key not in common}
    frequency = Counter(row["body"] for row in left.values())
    paths = Counter(path for path, _ in left)
    for (path, name), previous in sorted(left.items()):
        exact = [row for row in right.values() if row["body"] == previous["body"]]
        mapped = renames.get(path, path)
        local = [row for (candidate, _), row in right.items() if candidate == mapped]
        if len(exact) == frequency[previous["body"]] == 1:
            candidate, reason = exact[0], "same_body"
        elif not exact and len(local) == paths[path] == 1:
            candidate, reason = local[0], "changed_body_needs_review"
        else:
            issues.append({"reason": "unmatched_symbol", "site": previous["site"]})
            continue
        edges.append({"from": {"path": path, "symbol": name},
                      "to": {"path": candidate["site"]["path"], "symbol": candidate["symbol"]},
                      "scope": scope, "relation": "related", "reason": reason, "method": "cn.git/1",
                      "site": {"old": previous, "new": candidate}, "auto_eligible": False})
    targets = Counter((edge["to"]["path"], edge["to"]["symbol"]) for edge in edges)
    ambiguous = {key for key, count in targets.items() if count > 1}
    if ambiguous:
        issues.append({"reason": "ambiguous_target"})
        edges = [e for e in edges if (e["to"]["path"], e["to"]["symbol"]) not in ambiguous]
    return edges, issues


def symbol_history(root: Path, base: str, paths: list[str], *, conditions: str) -> dict:
    """Сравнить разрешённый срез доверенного репозитория и рабочие байты, включая новые файлы."""
    if (not COMMIT.fullmatch(base) or not isinstance(paths, list) or not 1 <= len(paths) <= 64
            or len(paths) != len(set(paths))):
        raise ValueError("expected full commit and distinct source paths")
    project = Project(root)
    root = project.root
    for name in paths:
        path = project._path(require_text(name, "path", 500))
        if (path.suffix not in (".mjs", ".js", ".ts", ".mts") or contains_secret(name)
                or name.endswith((".d.ts", ".d.mts")) or path.is_dir()):
            raise ValueError("expected JS/TS source paths")
    if Path(_git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve() != root:
        raise ValueError("expected checkout root")
    if _git(root, "cat-file", "-t", base).strip() != b"commit":
        raise ValueError("expected commit id")
    head = _git(root, "rev-parse", "--verify", "HEAD").decode().strip()
    diff = _git(root, "diff", "--no-ext-diff", "--no-textconv", "--find-renames=30%",
                "--name-status", "-z", base, "--", *paths)
    renames = {}
    fields = iter(diff.rstrip(b"\0").decode().split("\0")) if diff else iter(())
    for status in fields:
        path = next(fields)
        if status.startswith("R"):
            renames[path] = next(fields)
    old, new, previous = {}, {}, {}
    tree = _git(root, "ls-tree", "-z", "-l", base, "--", *paths)
    for entry in tree.split(b"\0"):
        if not entry:
            continue
        metadata, raw_path = entry.split(b"\t", 1)
        mode, kind, oid, size = metadata.split()
        name = raw_path.decode()
        if (name not in paths or mode not in (b"100644", b"100755") or kind != b"blob"
                or int(size) > 262144):
            raise ValueError("unexpected historical object")
        raw = _git(root, "cat-file", "blob", oid.decode())
        previous[name] = sha256(raw).hexdigest()
        old.update(_symbols(name, parse(name, raw)))
    for name in paths:
        if project._path(name).is_file():
            new.update(_symbols(name, project.read(name)))
    scope = {"version": head, "conditions": require_text(conditions, "conditions", 500),
             "base": base, "checkout": digest(str(root)), "working_tree": digest(project.files)}
    edges, issues = _matching(old, new, renames, scope)
    result = {"schema": "cn.git/1", "scope": scope, "diff": sha256(diff).hexdigest(),
              "before": previous, "current": project.files, "renames": renames, "issues": issues,
              "edges": edges, "recorded": False}
    return {**result, "digest": digest(result)}
