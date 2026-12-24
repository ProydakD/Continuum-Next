"""Предпросмотр зависимостей без записи в журнал или выполнения JS."""
from __future__ import annotations

import re
from hashlib import sha256
from pathlib import Path

from .dependency_ast import Project, Unknown
from .ledger import canonical, require_text
from .privacy import contains_secret

ALGORITHM = "cn.esm/2"
_OPERATION = re.compile(r"(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|TRACE) /[^\s,|?#]* [1-5][0-9]{2} "
                        r"[\w.+-]+/[\w.+-]+")


def digest(value: object) -> str:
    return sha256(canonical(value).encode()).hexdigest()


def propose(root: Path, target: dict, *, conditions: str, version: str) -> dict:
    """Выделить одну проекцию. Истинность утверждения о поле проверяет адаптер контракта."""
    if not isinstance(target, dict):
        raise ValueError("expected an entry point")
    scope = {"conditions": require_text(conditions, "conditions", 500),
             "version": require_text(version, "version", 128)}
    module = require_text(target.get("module"), "module", 500)
    symbol = require_text(target.get("export"), "export", 128)
    argument = target.get("argument")
    operation = target.get("input")
    if type(argument) is not int or not 0 <= argument < 64:
        raise ValueError("expected argument index 0..63")
    if any(contains_secret(value) for value in (module, symbol, *scope.values())):
        raise ValueError("sensitive input")
    project = None
    projection = None
    edges = []
    issues = []
    try:
        if not isinstance(operation, str) or not _OPERATION.fullmatch(operation) or contains_secret(operation):
            raise Unknown("ambiguous_operation")
        project = Project(root)
        result = project.projection(module, symbol, argument)
        if any(contains_secret(value) for value in (*result.path, *project.files)):
            raise Unknown("sensitive_input")
        projection = {"operation": operation, "property": list(result.path), "files": project.files}
        edges.append({"relation": "requires", "from": {"module": module, "export": symbol, "argument": argument},
                      "to": {"operation": operation, "property": list(result.path)}, "site": result.site,
                      "scope": scope, "method": ALGORITHM, "reason": "return_projects_argument"})
    except Unknown as exc:
        issues.append(str(exc))
    except RecursionError:
        issues.append("analysis_limit")
    except (OSError, RuntimeError):
        issues.append("source_unavailable")
    preview = {"schema": "cn.dependencies/1", "algorithm": ALGORITHM, "scope": scope,
               "input_digest": digest(target), "snapshot": digest(project.files if project else {}),
               "projection": projection, "edges": edges, "issues": issues, "recorded": False}
    if project and project.requires_resolution_check:
        preview["requires_resolution_check"] = True
    return {**preview, "digest": digest(preview)}
