"""Чистый процесс E2. Получает checkout, точку входа, границы и данные CI, но не граф."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from time import perf_counter

from continuum_next.dependencies import propose
from continuum_next.dependency_ci import NodeReport, node_receipt, report_links, test_links
from continuum_next.dependency_git import symbol_history
from continuum_next.ledger import canonical


def extract(root: Path, *, base: str, paths: list[str], target: dict, reference: dict, scope: dict,
            exit_code: int, job: str) -> dict:
    start = perf_counter()
    code = (root / target["module"]).read_text(encoding="utf-8")
    match = re.search(r"\breturn\s+\w+\.(\w+)", code)
    weak = []
    if match:
        weak.append({"from": {k: target[k] for k in ("module", "export", "argument")},
                     "to": {"operation": target["input"], "property": [match[1]]},
                     "relation": "requires", "scope": scope, "method": "first_literal_dot",
                     "site": {"path": target["module"], "line": code[:match.start()].count("\n") + 1}})
    weak_end = perf_counter()
    projection = propose(root, target, **scope)
    tests = test_links(root, target, ["check.mjs"], **scope)
    ast_end = perf_counter()
    history = symbol_history(root, base, paths, conditions=scope["conditions"])
    git_end = perf_counter()
    report = NodeReport(root / "report.xml", root / "sources.json", exit_code, job, scope["version"], scope["conditions"])
    observed = node_receipt(report)
    ci = report_links(tests, observed, reference)
    return {"weak": weak, "projection": projection, "tests": tests, "history": history, "ci": ci,
            "observed": observed, "milliseconds": {"weak": (weak_end - start) * 1000, "ast": (ast_end - weak_end) * 1000,
            "git": (git_end - ast_end) * 1000, "ci": (perf_counter() - git_end) * 1000}}


if __name__ == "__main__":
    print(canonical(extract(Path(sys.argv[1]), **json.load(sys.stdin))))
