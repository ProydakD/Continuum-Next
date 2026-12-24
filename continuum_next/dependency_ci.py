"""Связь JS-читателя с тестом и просмотр квитанций CI через штатные предложения."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import file_digest, sha256
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

from . import receipts, suggestions
from .dependencies import digest, propose
from .dependency_ast import Project, Unknown
from .ledger import DIGEST, require_text
from .privacy import contains_secret
from .store import ConflictError, Store


def test_links(root: Path, target: dict, tests: list[str], *, version: str, conditions: str) -> dict:
    """От адреса читающей функции к тесту; статический вызов — не доказательство корректности."""
    preview = propose(root, target, version=version, conditions=conditions)
    if not isinstance(tests, list) or not 1 <= len(tests) <= 64 or len(set(tests)) != len(tests):
        raise ValueError("expected distinct test paths")
    reader = {k: target[k] for k in ("module", "export", "argument")}
    edges, issues = [], []
    project = Project(root)
    try:
        entry = project.load(reader["module"])
        if digest(project.files) != preview["snapshot"]:
            raise Unknown("changed_reader")
        fn = project.resolve(entry, (entry.name, reader["export"]))
        for path in tests:
            for hit in project.tests(require_text(path, "test", 500), fn):
                if contains_secret(path) or contains_secret(hit["test"]):
                    raise Unknown("sensitive_test")
                edges.append({"relation": "related", "from": reader,
                              "to": {"test": hit["test"], "path": path}, "site": hit["site"],
                              "scope": preview["scope"], "method": "cn.node-test/1", "reason": "calls_reader"})
    except Unknown as exc:
        issues.append(str(exc))
        edges = []
    except (OSError, RuntimeError):
        issues.append("test_unavailable")
        edges = []
    result = {"schema": "cn.test-links/1", "reader": preview["digest"], "snapshot": digest(project.files),
              "edges": edges, "issues": issues, "recorded": False}
    return {**result, "digest": digest(result)}


@dataclass(frozen=True)
class NodeReport:
    """Только явные локальные входы того же прогона; запуск проверок вне адаптера."""
    junit: Path
    artifact: Path
    exit_code: int
    job: str
    commit: str
    conditions: str


def node_receipt(report: NodeReport) -> dict:
    """Валидация Node JUnit, включая сводку и состав набора, до извлечения имён."""
    if type(report.exit_code) is not int:
        raise ValueError("expected exit code")
    row = receipts.execute(SimpleNamespace(kind="test", status=None, node_junit=True, suite_digest=True,
                           junit=report.junit, exit_code=report.exit_code, artifact=None, output=None,
                           replace=False, pytest_summary=None, job=report.job, commit=report.commit,
                           conditions=report.conditions))
    with report.junit.open("rb") as stream:
        raw = stream.read(16 * 1024 * 1024 + 1)
    if row["artifact_sha256"] != sha256(raw).hexdigest():
        raise ValueError("JUnit changed")
    if report.artifact.samefile(report.junit):
        raise ValueError("expected independent artifact")
    with report.artifact.open("rb") as stream:
        artifact = file_digest(stream, "sha256").hexdigest()
    if artifact == row["artifact_sha256"]:
        raise ValueError("JUnit is not the build artifact")
    cases = [case.get("name") for case in ElementTree.fromstring(raw.decode("utf-8-sig")).iter("testcase")]
    # Не сохранять потенциально чувствительные имена чужих тестов; для сопоставления нужен только отпечаток.
    return {**row, "artifact_sha256": artifact, "artifact_kind": "file",
            "junit_sha256": row["artifact_sha256"], "case_digests": sorted(map(digest, cases))}


_IDENTITY = ("kind", "job", "environment", "commit", "artifact_kind", "artifact_sha256", "suite_sha256")


def ci_signal(row: dict, expected: dict) -> dict:
    """Привязка только к утверждению об успехе job в согласованной области, а не к гарантии API."""
    if row.get("status") not in receipts.STATUSES:
        raise ValueError("invalid status")
    if row["status"] not in ("passed", "failed"):
        return {"issues": ["no_result:" + row["status"]], "edges": []}
    mismatches = [k for k in _IDENTITY if not row.get(k) or expected.get(k) != row[k]]
    if mismatches:
        return {"issues": ["mismatch:" + k for k in mismatches], "edges": []}
    if (row["kind"] != "test" or row["artifact_kind"] != "file"
            or not receipts.COMMIT.fullmatch(row["commit"])
            or any(not DIGEST.fullmatch(row[k]) for k in ("artifact_sha256", "suite_sha256"))):
        raise ValueError("invalid receipt identity")
    passed = row["status"] == "passed"
    scope = {"conditions": row["environment"], "version": row["commit"]}
    source = "ci:" + row["job"]
    pair = ["continuum.suite-artifact/1", row["suite_sha256"], row["artifact_sha256"]]
    signal = {"source": source, "check": row["job"], "project_version": row["commit"], **scope,
              "actual": passed, "expected": True, "sha256": digest(pair)}
    edge = {"from": {"check": row["job"]}, "to": {"source": source, "sha256": signal["sha256"]},
            "relation": "support" if passed else "contradicts", "method": "cn.ci/1",
            "site": {"symbol": row["job"], "suite": row["suite_sha256"]}, "scope": scope,
            "reason": row["status"]}
    return {"issues": [], "edges": [edge], "signal": signal}


def report_links(tests: dict, row: dict, expected: dict) -> dict:
    """Состав тестов связывает job с модулем, но не делает его результатом каждого testcase."""
    proposal = ci_signal(row, expected)
    if "signal" not in proposal:
        return proposal
    observation = proposal["edges"][0]
    if tests.get("schema") != "cn.test-links/1" or tests["issues"]:
        raise ValueError("unresolved test links")
    seen = set()
    for edge in tests["edges"]:
        name = digest(edge["to"]["test"])
        if (edge["scope"] != observation["scope"] or name in seen
                or row.get("case_digests", []).count(name) != 1):
            raise ValueError("ambiguous or missing case in this scope")
        seen.add(name)
        proposal["edges"].append({"from": observation["from"], "to": edge["to"], "relation": "related",
                                  "scope": edge["scope"], "site": edge["site"], "method": "cn.ci/1",
                                  "reason": "case_in_checked_suite"})
    return proposal


def review_reports(store: Store, task_id: str, reports: list[tuple[NodeReport, dict]], *,
                   bindings: list[dict] | None = None, accept: str | None = None,
                   groups: list[int] | None = None, result: str | None = None,
                   next_step: str | None = None, workspace: str = "lab") -> dict:
    """Пересчитать пакет на каждом обращении. Принимаются только группы из явного просмотра."""
    if not 1 <= len(reports) <= 64:
        raise ValueError("expected 1..64 reports")
    sources, rows, edges, issues = [], [], [], []
    for index, (report, expected) in enumerate(reports):
        observation = node_receipt(report)
        sources.append(digest([observation, expected]))
        proposal = ci_signal(observation, expected)
        issues.extend({"index": index, "reason": reason} for reason in proposal["issues"])
        if "signal" in proposal:
            rows.append(proposal["signal"])
            edges.extend(proposal["edges"])
    if not rows:
        if accept is not None:
            raise ConflictError("reports changed")
        return {"issues": issues, "edges": [], "groups": [], "recorded": False}
    preview = suggestions.suggest(store, task_id, rows, workspace, bindings=bindings, channel="node-report")
    current = digest({"sources": sources, "preview": preview["digest"]})
    response = {"edges": edges, "issues": issues, "digest": current}
    if accept is None:
        if groups is not None:
            raise ValueError("select groups only when accepting")
        return {**preview, **response}
    if accept != current:
        raise ConflictError("reports changed")
    saved = suggestions.save_suggestions(
        store, task_id, rows, workspace, bindings=bindings, channel="node-report", expected_revision=preview["revision"],
        result=require_text(result, "result"), next_step=require_text(next_step, "next_step"),
        accept=preview["digest"], groups=groups, release=False)
    return {**saved, **response}
