"""Подсказки из результатов проверки. Ни чтений source, ни запуска команд из текста."""
from __future__ import annotations

import json
import operator
import re
from collections import defaultdict
from collections.abc import Callable, Iterator
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from typing import NamedTuple

from . import impact
from .freshness import IDENTITY, UNUSABLE
from .ledger import (
    Ledger,
    canonical,
    check_fields,
    identifier,
    require_text,
    unique_fields,
)
from .privacy import contains_secret
from .receipts import PYTEST_COUNT, pytest_counts
from .store import ConflictError, Store

AUTO_TYPES = ("test", "observation", "counterexample", "attempt")
MAX_BYTES = 65536
_COMPARISONS = {"==": operator.eq, "<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}
_COMMON = ("source", "conditions", "project_version", "version", "sha256")
_COST = ("seconds", "cost", "retry_when")
_NUMBER = r"[0-9]{1,9}"
_RAN = re.compile(rf"Ran ({_NUMBER}) tests? in [0-9]+(?:\.[0-9]+)?s")
_NODE = re.compile(rf"[#ℹ] tests {_NUMBER}")
_PYTEST_STOP = re.compile(
    r"!+ (?:KeyboardInterrupt|_pytest\.outcomes\.Exit)(?: !+|:.*)"
    r"|Tests pass, but maximum allowed warnings exceeded: [0-9]+ > [0-9]+"
)
_WARNINGS = {
    "changed_criterion": "Условия или критерий проверки изменились. Сверьте исходную цель и порог.",
    "review_threshold": "У вывода нет точного машинного критерия. Вручную сверьте порог и смысл замера.",
    "new_check": "Нет привязки к прежнему выводу в этих условиях. Если проверку переименовали, сверьте ID для claim.",
    "unresolved_binding": "Нет подтверждённой привязки. Сверьте проверку и условия с владельцем.",
    "scope_mismatch": "Условия не совпадают с областью вывода. Проверьте явную привязку перед записью.",
    "ambiguous_criterion": "Для проверки в этой среде есть разные критерии. Уточните цель и порог.",
    "ambiguous_target": "Несколько выводов совпадают. Проверьте контракт и укажите один ID в claim.",
    "different_check": "Указанный вывод связан с другой проверкой. Сверьте ID и имя проверки.",
    "ambiguous_input": "У источника несколько оснований или редакций. Уточните зависимость через depends_on.",
    "watch_job_mismatch": "Имя задания не совпадает с разрешённым для этого источника.",
    "watch_identity_missing": "Не хватает версии или SHA-256 для сопоставления с текущей сверкой.",
    "watch_result_mismatch": "Результат не совпадает с текущим заданием. Проверьте отчёт до записи.",
}


def _signal_float(literal: str) -> float:
    """Не публиковать число, если JSON → float → JSON меняет его десятичное значение."""
    value = float(literal)
    try:
        if Decimal(literal) == Decimal(str(value)):
            return value
    except InvalidOperation:
        pass  # Экспонента выходит за диапазон Decimal.
    raise ValueError("signals: потеря точности числа, используйте целые единицы измерения")


def _report(signals: list[dict] | bytes, *, field: str = "signals", minimum: int = 1) -> tuple[list[dict], str]:
    if not isinstance(signals, (list, bytes)):
        raise ValueError(f"{field}: expected an array")
    try:
        raw = signals if isinstance(signals, bytes) else canonical(signals).encode()
        if len(raw) > MAX_BYTES:
            raise ValueError(f"{field} exceed 64 KiB")
        rows = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_fields, parse_float=_signal_float)
        canonical(rows).encode()  # Отсеять NaN, бесконечности и непарные суррогаты.
    except RecursionError as exc:
        raise ValueError("слишком глубокая вложенность JSON") from exc
    except TypeError as exc:
        raise ValueError(f"{field}: expected JSON values") from exc
    if not isinstance(rows, list) or not minimum <= len(rows) <= 64 or not all(isinstance(s, dict) for s in rows):
        raise ValueError(f"expected an array of {minimum}..64 {field}")
    return rows, sha256(raw).hexdigest()


class _BindingMismatch(ValueError):
    """Карта корректна по форме, но не соответствует этому отчёту или ревизии."""


class _BindingKey(NamedTuple):
    check: str
    source: str
    conditions: str
    project_version: str


def _owner_bindings(rows: list[dict], bindings: list[dict] | bytes, task: dict,
                    ledger: Ledger) -> tuple[dict[int, str], list]:
    """Сверить карту с исходной ревизией, не добавляя claim в отчёт."""
    owners = {}
    items, _ = _report(bindings, field="bindings", minimum=0)
    for item in items:
        check_fields(item, {*_BindingKey._fields, "claim"})
        key = _BindingKey(*(require_text(item[k], k, 128 if k == "project_version" else 500)
                            for k in _BindingKey._fields))
        claim = identifier(item["claim"])
        if key in owners:
            raise ValueError("bindings: duplicate check, source, conditions and project_version")
        if claim not in ledger.claims or claim in ledger.withdrawn:
            raise _BindingMismatch("bindings: unknown or withdrawn claim")
        if ledger.claims[claim].get("scope", key.conditions) != key.conditions:
            raise _BindingMismatch("bindings: claim scope does not match conditions")
        if task.get("version") and task["version"] != key.project_version:
            raise _BindingMismatch("bindings: project_version does not match task")
        owners[key] = claim
    matched = set()
    targets = {}
    for index, row in enumerate(rows):
        if "check" not in row or "hypothesis" in row:
            continue
        values = (row.get("check"), row.get("source"), row.get("conditions"),
                  row.get("project_version", task.get("version")))
        if not all(isinstance(value, str) for value in values):
            continue
        key = _BindingKey(*(value.strip() for value in values))
        if key in owners:
            if "claim" in row and row["claim"] != owners[key]:
                raise _BindingMismatch("bindings: conflicting explicit claim")
            targets[index] = owners[key]
            matched.add(key)
    if owners.keys() != matched:
        raise _BindingMismatch("bindings: no signal with matching check, source, conditions and project_version")
    return targets, sorted(owners.items())


class _Summary(NamedTuple):
    passed: bool | None
    text: str
    partial: bool = False


def _node_summary(lines: list[str], prefix: list[str]) -> _Summary | None:
    """Полная сводка node --test (tap/spec). Не сохранять стеки и имена тестов."""
    if len(lines) < 8 or not re.fullmatch(r"[#ℹ] duration_ms [0-9]+(?:\.[0-9]+)?", lines[7]):
        return None
    fields = ("tests", "suites", "pass", "fail", "cancelled", "skipped", "todo")
    numbers = []
    for field, line in zip(fields, lines[:7], strict=True):
        item = re.fullmatch(rf"[#ℹ] {field} ({_NUMBER})", line)
        if not item:
            return None
        numbers.append(int(item[1]))
    total, _, passed, failed, cancelled, skipped, todo = numbers
    if not total or total != passed + failed + cancelled + skipped + todo:
        return None
    diagnostic = len(lines) > 8
    if diagnostic and lines[8] != "✖ failing tests:":
        return None
    # after может обрушить весь suite, не добавив ни одного упавшего testcase.
    failed_suite = diagnostic or any(re.match(r"^(?:not ok(?:\s|$)|✖ )", line) for line in prefix)
    missing = [f"{n} {name}" for n, name in ((cancelled, "cancelled"), (skipped, "skipped"), (todo, "todo")) if n]
    if failed:
        hook_failed = any(re.fullmatch(r"""failureType: ['"]hookFailed['"]""", line) for line in prefix)
        hook_trace = any(line.startswith(("at TestHook.run ", "at TestHook.runInAsyncScope "))
                         for line in lines[8:])
        # При завершении дочернего процесса файл сам становится упавшим
        # тестом. Проверка могла даже не зарегистрироваться.
        process_failed = (any(re.fullmatch(r"exitCode: [0-9]+", line) for line in prefix)
                          or "'test failed'" in lines[8:])
        if hook_failed or hook_trace or process_failed:
            return _Summary(None, "Сбой окружения node --test")
    if not failed and (missing or failed_suite):
        return _Summary(None, "Неполная проверка node --test")
    result = (f"{failed} failed, " if failed else "") + f"{passed} passed"
    return _Summary(not failed, ", ".join([result, *missing]), partial=bool(missing))


def _summary(output: str) -> _Summary | None:
    """Только завершающая сводка. Ошибка стенда не опровергает проверку."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines:
        return None
    starts = [i for i, line in enumerate(lines)
              if _NODE.fullmatch(line) or _RAN.fullmatch(line) or PYTEST_COUNT.match(line.strip("= "))]
    if len(starts) != 1:
        return None  # Не принимать последнюю из склеенных сводок за полный результат.
    first, = starts
    if _NODE.fullmatch(lines[first]):
        return _node_summary(lines[first:], lines[:first])
    prefix = lines[:first]
    lines = lines[first:]
    if len(lines) == 2 and (ran := _RAN.fullmatch(lines[0])):
        total = int(ran[1])
        if not total:
            return None
        if lines[-1] == "OK":
            return _Summary(True, f"{total} passed")
        match = re.fullmatch(r"FAILED \(failures=([0-9]{1,9})\)", lines[-1])
        if match and (failures := int(match[1])):
            # AssertionError из фикстуры тоже попадает в failures.
            if any(re.fullmatch(r'File ".+", line [0-9]+, in (?:setUp|tearDown|asyncSetUp|asyncTearDown)', line)
                   for line in prefix):
                return _Summary(None, "Сбой фикстуры unittest")
            if failures == 1:
                return _Summary(False, f"1 failed, {total - 1} passed")
            # Несколько subTest могут упасть в одном методе unittest.
            unit = "test" if total == 1 else "tests"
            return _Summary(False, f"{total} {unit} run, {failures} failures")
        if lines[-1].startswith(("FAILED (", "OK (")):
            return _Summary(None, "Неполная проверка unittest")
        return None
    # pytest.exit с собственным кодом завершения может допечатать баннер после сводки.
    if len(lines) > 1 and not _PYTEST_STOP.fullmatch(lines[1]):
        return None
    counts = pytest_counts(lines[0])
    if not counts:
        return None
    if any(counts.get(k) for k in ("error", "errors", "xfailed", "skipped", "xpassed", "deselected")):
        return _Summary(None, "Неполная проверка pytest")
    # pytest сообщает успешные subtests отдельно. Они не заменяют итог
    # верхнего уровня и не прибавляются к числу прошедших тестов.
    if not counts.get("failed") and not counts.get("passed"):
        return None
    # При прерывании pytest всё ещё печатает число уже прошедших тестов.
    stopped = len(lines) > 1 or any(_PYTEST_STOP.fullmatch(line) for line in prefix)
    if stopped and not counts.get("failed"):
        return _Summary(None, "Неполная проверка pytest")
    fields = ("failed", "passed", "subtest passed", "subtests passed")
    result = ", ".join(f"{counts[k]} {k}" for k in fields if counts.get(k))
    return _Summary(not counts.get("failed"), result, partial=stopped)


def _measurement(row: dict) -> tuple[bool, str, str]:
    check_fields(row, {"actual", "expected", "check"}, (*_COMMON, "claim", "op"))
    op = require_text(row.get("op", "=="), "op", 2)
    actual, expected = row["actual"], row["expected"]
    numeric = all(type(x) in (float, int) for x in (actual, expected))
    if op not in _COMPARISONS or not (numeric or (op == "==" and type(actual) is type(expected)
                                                and type(actual) in (bool, str))):
        raise ValueError("expected two numbers, or two strings/booleans for ==")
    if isinstance(actual, str):
        for value in (actual, expected):
            require_text(value, "measurement", 400)
    target = f"{op} {canonical(expected)}"
    return _COMPARISONS[op](actual, expected), f"{canonical(actual)} (ожидалось {target})", target


def _declared_criterion(claim: dict) -> str | None:
    """Только явный «имя оператор JSON-значение», без интерпретации произвольной прозы."""
    label = claim.get("test", claim["id"])
    if not claim["text"].startswith(label + " "):
        return None
    op, _, literal = claim["text"][len(label):].strip().partition(" ")
    if op not in _COMPARISONS:
        return None
    try:
        value = json.loads(literal)
        if type(value) in (int, float) or (op == "==" and type(value) in (str, bool)):
            return f"{op} {canonical(value)}"
    except (ValueError, RecursionError):
        return None
    return None


def _entry(kind: str, **fields) -> dict:
    row = {"kind": kind, **fields}
    key = sha256(canonical(row).encode()).hexdigest()[:20]
    return {"id": f"sg-{kind}-{key}", **row}


def _duplicate(entry: dict, ledger: Ledger) -> bool:
    table = {"claim": ledger.claims, "evidence": ledger.evidence, "attempt": ledger.attempts}[entry["kind"]]
    # Не воскрешать отозванное, в том числе под новым идентификатором.
    fields = {k: v for k, v in entry.items() if k != "id"}
    return any(all(row.get(k) == v for k, v in fields.items()) for row in table.values())


def _target(label: str, ledger: Ledger, binding: str | None = None, *,
            conditions: str | None = None, owner: str | None = None) -> tuple[str | None, str | None]:
    matches = [key for key, c in ledger.claims.items() if label in (key, c.get("test"))]
    if owner is not None:
        # Имя, занятое на другом стенде, не мешает согласованному переименованию здесь.
        matches = [key for key in matches if ledger.claims[key].get("scope", conditions) == conditions]
        binding = owner
    if binding is not None:
        if binding not in ledger.claims:
            return None, "unknown_target"
        if matches and binding not in matches:
            return None, "different_check"
        matches = [binding]
    elif conditions is not None and matches:
        # Один job бывает в нескольких окружениях. Без scope старый вывод
        # остаётся общей целью, а при двух подходящих целях не выбираем за автора.
        matches = [key for key in matches if ledger.claims[key].get("scope", conditions) == conditions]
        if not matches:
            return None, "scope_mismatch"
    if len(matches) > 1:
        return None, "ambiguous_target"
    if matches and matches[0] in ledger.withdrawn:
        return None, "withdrawn_target"
    return (matches[0] if matches else None), None


def _dependency_target(name: str, ledger: Ledger, conditions: str) -> tuple[str | None, str | None]:
    # Явный ID можно указать и для другой среды. Метка обязана совпасть по условиям.
    return _target(name, ledger, conditions=None if name in ledger.claims else conditions)


def _hypothesis(row: dict, ledger: Ledger, source: str, conditions: str) -> dict | str:
    check_fields(row, {"hypothesis"}, (*_COMMON, "depends_on", "inputs"))
    dependencies, inputs = row.get("depends_on", []), row.get("inputs", [])
    if not isinstance(dependencies, list) or not isinstance(inputs, list) or len(dependencies) + len(inputs) > 16:
        raise ValueError("depends_on and inputs must be arrays of at most 16 labels in total")
    parents = []
    for label in dependencies:
        name = require_text(label, "depends_on", 500)
        target, error = _dependency_target(name, ledger, conditions)
        if target is None:
            return error or "unknown_dependency"
        if target not in parents:
            parents.append(target)
    if inputs:
        claims = ledger.assess()
        for label in inputs:
            name = require_text(label, "input", 500)
            # Путь сборки известен, а ID вывода нет. Выбираем его только при единственной связке.
            matches = {(e["claim"], e.get("version"), e.get("sha256")) for key, e in ledger.evidence.items()
                       if e["source"] == name and e.get("conditions") == conditions
                       and key not in ledger.withdrawn and e["claim"] not in ledger.withdrawn
                       and ledger.checks.state(key) not in UNUSABLE}
            if len(matches) != 1:
                return "ambiguous_input" if matches else "unknown_input"
            target = matches.pop()[0]
            if claims[target]["state"] != "supported":
                return "unknown_input"
            if target not in parents:
                parents.append(target)
    scope = " · ".join([source, conditions, *(row[k] for k in ("version", "sha256") if k in row)])
    if len(scope) > 500:
        return "scope_too_long"
    claim = _entry("claim", text=require_text(row["hypothesis"], "hypothesis", 1500), requires=parents, scope=scope)
    return {"type": "dependency" if parents else "hypothesis", "reason": "hypothesis_without_support",
            "claims": [claim["id"]], "entries": [claim], "auto_eligible": False}


def _attempt(row: dict, target: str | None, check: str, summary: str, project: str | None,
             source: str, conditions: str, receipt: str | None) -> dict | str:
    if not project or "seconds" not in row or "cost" not in row:
        return "attempt_needs_project_version_seconds_cost"
    entries = []
    if not target:
        claim = _entry("claim", text=f"{check} завершается успешно", scope=conditions, test=check, requires=[])
        entries.append(claim)
        target = claim["id"]
    retry = row.get("retry_when", "После устранения сбоя или изменения условий проверки")
    attempt = _entry("attempt", text=check, hypotheses=[target], status="failed", conditions=conditions,
                     version=project, source=source, result=summary, seconds=row["seconds"], cost=row["cost"],
                     retry_when=require_text(retry, "retry_when", 500), **({"evidence_id": receipt} if receipt else {}))
    return {"type": "attempt", "reason": "do_not_repeat_in_same_conditions", "claims": [target],
            "entries": [*entries, attempt]}


def _check(row: dict, ledger: Ledger, project: str | None, source: str, conditions: str,
           receipt: str | None, identity: dict, owner: str | None) -> dict | str:
    check = require_text(row.get("check"), "check", 500)
    target, error = _target(check, ledger, identifier(row["claim"]) if "claim" in row else None,
                            conditions=conditions, owner=owner)
    if error == "scope_mismatch":
        # Тесту можно предложить отдельный вывод о новом окружении. Для
        # замера не переносим порог между стендами, для сбоя — цель попытки.
        if "job_state" not in row and "output" not in row:
            return "changed_criterion" if "actual" in row else error
    elif error:
        return error
    if target and owner is None and "claim" not in row and ledger.claims[target].get("test", check) != check:
        return "different_check"
    partial = False
    if "blocked" in row:
        check_fields(row, {"check", "blocked"}, (*_COMMON, *_COST, "claim"))
        return _attempt(row, target, check, require_text(row["blocked"], "blocked", 1500),
                        project, source, conditions, receipt)
    if "job_state" in row:
        passed = row["job_state"] == "passed"
        result = f"{row['job_state']} · {row['version']}"
        kind, criterion = "test", "завершается успешно"
    elif "output" in row:
        check_fields(row, {"output", "check"}, (*_COMMON, *_COST, "claim", "exit_code"))
        if not isinstance(row["output"], str):
            raise ValueError("output must be a string")
        summary = _summary(row["output"])
        if row.get("exit_code") and (summary is None or summary.passed):
            summary = _Summary(None, "Проверка завершилась с ненулевым кодом")
        if summary is None:
            return "no_final_summary"
        passed, result, partial = summary
        if passed is None:
            return _attempt(row, target, check, result, project, source, conditions, receipt)
        if not passed and "exit_code" in row and row["exit_code"] != 1:
            partial = True
        kind, criterion = "test", "завершается успешно"
    else:
        passed, result, criterion = _measurement(row)
        kind = "observation"
    entries = []
    if not target:
        claim = _entry("claim", text=f"{check} {criterion}", scope=conditions, test=check, requires=[])
        entries.append(claim)
        target = claim["id"]
    elif target.startswith("sg-claim-"):
        previous = ledger.claims[target]
        label = previous.get("test", check) if owner else check
        if previous["text"] != f"{label} {criterion}" or previous.get("scope") != conditions:
            return "changed_criterion"
    elif (declared := _declared_criterion(ledger.claims[target])) is not None and declared != criterion:
        return "changed_criterion"
    entries.append(_entry("evidence", claim=target, source=source, conditions=conditions, **identity,
                          stance="supports" if passed else "contradicts", text=f"{check}: {result}"))
    draft = {"type": kind if passed else "counterexample", "claims": [target], "entries": entries,
             "reason": "check_succeeded" if passed else "check_failed"}
    if partial:
        draft["auto_blocked"] = "partial_run"
    # Совпадения имени измерителя недостаточно: нельзя подменить порог в отчёте.
    if kind == "observation" and target in ledger.claims and ledger.claims[target]["text"] != f"{check} {criterion}":
        draft.update(auto_blocked="review_threshold", warning=_WARNINGS["review_threshold"])
    return draft


def _receipts(ledger: Ledger, claims: dict, report: str) -> dict:
    """Доверять только ранее сверенным байтам, а не произвольному verified в сигнале."""
    return {(obs["source"], obs.get("conditions"), obs.get("version")): key
            for key, obs in ledger.evidence.items()
            if obs.get("sha256") == report and key not in ledger.withdrawn and obs["stance"] == "supports"
            and ledger.checks.state(key) == "verified" and claims[obs["claim"]]["state"] == "supported"}


def _unusable(ledger: Ledger, source: str, conditions: str, identity: dict) -> bool:
    if ledger.checks.blocker({"source": source, "conditions": conditions, **identity}):
        return True
    for key, obs in ledger.evidence.items():
        if obs["source"] != source or obs.get("conditions", conditions) != conditions:
            continue
        state = ledger.checks.state(key)
        if state not in UNUSABLE:
            continue
        # Нельзя обойти пересмотр, потеряв часть идентичности. Но после A → B → A
        # старая stale-запись не запрещает НОВЫЙ замер A: это решает impact.inherited.
        if not identity or any(k in obs and k not in identity for k in IDENTITY):
            return True
        if state == "invalidated" and all(obs.get(k) == v for k, v in identity.items()):
            return True
    return False


def _candidate(row: dict, task: dict, ledger: Ledger, receipts: dict, owner: str | None) -> dict | str:
    if any(contains_secret(value) for value in row.values() if isinstance(value, str)):
        return "sensitive_input"
    if not row.get("source") or not row.get("conditions"):
        return "missing_source_or_conditions"
    source = require_text(row["source"], "source", 500)
    conditions = require_text(row["conditions"], "conditions", 500)
    project = task.get("version")
    if ("job_state" in row and project and re.fullmatch("[a-f0-9]{40}|[a-f0-9]{64}", project)
            and row["version"] != project):
        return "project_version_mismatch"
    if "project_version" in row:
        observed = require_text(row["project_version"], "project_version", 128)
        if project and observed != project:
            return "project_version_mismatch"
        project = observed
    identity = {k: row[k] for k in IDENTITY if k in row}
    Ledger._identity(identity)
    if "hypothesis" in row:
        draft = _hypothesis(row, ledger, source, conditions)
    else:
        receipt = receipts.get((source, conditions, identity.get("version"))) if "sha256" not in identity else None
        if receipt:
            identity["sha256"] = ledger.evidence[receipt]["sha256"]
        if _unusable(ledger, source, conditions, identity):
            return "stale_source"
        if project and not task.get("version"):
            identity["project_version"] = project
        draft = _check(row, ledger, project, source, conditions, receipt, identity, owner)
        if isinstance(draft, dict):
            target = draft["claims"][0]
            claim = ledger.claims.get(target)
            if receipt:
                draft["receipt"] = receipt
            if owner or "claim" in row:
                draft["auto_blocked"] = "manual_binding"
                if claim.get("scope", conditions) != conditions:
                    draft["warning"] = _WARNINGS["scope_mismatch"]
            elif not claim or claim["revision"] > task["revision"]:
                draft.update(auto_blocked="new_check", warning=_WARNINGS["new_check"])
            elif target.startswith("sg-claim-"):
                draft["auto_blocked"] = "generated_target"
            draft["auto_eligible"] = bool("job_state" not in row and "auto_blocked" not in draft
                                          and receipt and claim and claim["revision"] <= task["revision"]
                                          and row["check"] == claim.get("test")
                                          and claim.get("scope", conditions) == conditions
                                          and project and row.get("project_version") == task.get("version"))
    if isinstance(draft, str):
        return draft
    return {**draft, "source": source, "conditions": conditions}


def _jobs(observations: list[dict]) -> list[dict]:
    jobs = [{"source": item["source"], "conditions": item["conditions"], "check": item["job"],
             "job_state": item["state"], **item.get("observed", {})}
            for item in observations if "job" in item]
    if not jobs:
        raise ValueError("нужен --watch с источником test, ci, build или deploy")
    return jobs


def _watch_issue(observed: dict, row: dict, draft: dict, ledger: Ledger) -> str | None:
    """Метка источника сама по себе не доказывает совпадение задания, коммита или байтов."""
    if "check" not in row:
        return None
    if "job" in observed and observed["job"] != row["check"]:
        return "watch_job_mismatch"
    state = observed["state"]
    if state not in ("measured", "passed", "failed"):
        return "watch_" + state
    entry = draft["entries"][-1]
    identity = ledger.evidence.get(draft.get("receipt"), row) if entry["kind"] == "attempt" else entry
    if not observed["observed"].keys() <= identity.keys():
        return "watch_identity_missing"
    if any(identity[k] != v for k, v in observed["observed"].items()):
        return "stale_source"
    if (entry["kind"] == "evidence" and state in ("passed", "failed")
            and (state == "passed") != (entry["stance"] == "supports")):
        return "watch_result_mismatch"
    return None


def _review_groups(candidates: list[dict], claims: dict, manual_targets: set[str]) -> list[dict]:
    """Компоненты связности включают прежние предпосылки и обе стороны альтернатив."""
    links = defaultdict(set)
    signals = defaultdict(list)
    for candidate in candidates:
        signals[candidate["claims"][0]].append(candidate["signal"])
    for key, claim in claims.items():
        for parent in claim["requires"] + claim.get("alternatives", []):
            links[key].add(parent)
            links[parent].add(key)
    visited = set()
    groups = []
    manual = set()
    for target in signals:
        if target in visited:
            continue
        pending, members = [target], []
        needs_owner = False
        while pending:
            key = pending.pop()
            if key in visited:
                continue
            visited.add(key)
            if key in manual_targets:
                needs_owner = True
            members.extend(signals.get(key, ()))
            pending.extend(links[key] - visited)
        if needs_owner:
            manual.update(members)
        groups.append({"id": min(members), "signals": sorted(members)})
    for candidate in candidates:
        if candidate["signal"] in manual:
            candidate["auto_eligible"] = False
            candidate.setdefault("auto_blocked", "manual_binding")
    return sorted(groups, key=lambda group: group["id"])


def _check_key(row: dict) -> tuple[str, str] | None:
    name, conditions = row.get("check"), row.get("conditions")
    if isinstance(name, str) and isinstance(conditions, str):
        return name.strip(), conditions.strip()
    return None


def _measurement_conflicts(rows: list[dict],
                           candidate: Callable[[int, dict], dict | str]) -> tuple[set[int], set[int]]:
    """У новой цели два разных критерия не могут получить приоритет по номеру строки."""
    keys = [_check_key(row) for row in rows]
    measured = {key for key, row in zip(keys, rows) if key and "actual" in row}
    definitions = defaultdict(set)
    proposed = {}
    attempts = set()
    for i, key in enumerate(keys):
        if key not in measured or keys.count(key) < 2 or "claim" in rows[i] or "hypothesis" in rows[i]:
            continue
        draft = candidate(i, rows[i])
        if isinstance(draft, str) or draft["entries"][0]["kind"] != "claim":
            continue
        proposed[i] = key
        if draft["type"] == "attempt":
            attempts.add(i)
        else:
            definitions[key].add(draft["claims"][0])
    conflicts = {i for i, key in proposed.items() if len(definitions[key]) > 1}
    return conflicts, attempts


def _ordered_signals(rows: list[dict], ledger: Ledger, attempts: set[int]) -> Iterator[tuple[int, dict]]:
    # Между шагами генератора вызывающий код пополняет проекцию журнала.
    # Не переставляем уже разрешимые ссылки из-за поздних дублей или сбоев.
    blocked = []
    deferred = []
    by_source = []
    for i, row in enumerate(rows):
        labels = row.get("depends_on")
        conditions = row.get("conditions")
        if row.get("inputs"):
            by_source.append((i, row))
        elif i in attempts:
            blocked.append((i, row))
        elif ("hypothesis" in row and isinstance(labels, list) and isinstance(conditions, str)
              and any(_dependency_target(s.strip(), ledger, conditions.strip())[0] is None
                      for s in labels if isinstance(s, str))):
            deferred.append((i, row))
        else:
            yield i, row
    yield from blocked
    yield from deferred
    yield from by_source


def suggest(store: Store, task_id: str, signals: list[dict] | bytes | None = None, workspace: str = "lab", *,
            bindings: list[dict] | bytes | None = None, channel: str = "python") -> dict:
    """Подготовить кандидатов из массива сигналов или точных байтов JSON. Ничего не публикует."""
    workspace = store._validate_workspace(workspace)
    observations = store._observe()
    rows, report = _report(_jobs(observations) if signals is None else signals)
    if signals is not None and any("job_state" in row for row in rows):
        raise ValueError("job_state is reserved for --from-watch")
    for row in rows:
        if "exit_code" in row and (type(row["exit_code"]) is not int or not {"check", "output"} <= row.keys()):
            raise ValueError("exit_code must be an integer with check and output")
    changes = []
    if observations:
        from .watch import changes as observed_changes

        changes = observed_changes(observations)
    # Одна проверка источников всего пакета, в той же транзакции, что чтение задачи.
    sources = [{"kind": "evidence", "id": i,
                **{k: row[k].strip() for k in ("source", "conditions", *IDENTITY) if isinstance(row.get(k), str)}}
               for i, row in enumerate(rows) if "hypothesis" not in row and isinstance(row.get("source"), str)]
    with store._tx() as conn:
        task, ledger = store._read(conn, task_id, workspace)
        if "rule" in task:
            raise ValueError("use a task, not a project rule")
        # При автозаписи отпечаток приходит из уже сверенной записи, не из самого JSON.
        sources.extend(e for e in ledger.evidence.values() if e.get("sha256") == report)
        stale = set(impact.inherited(store, conn, workspace, sources))
    owners, normalized = ({}, None) if bindings is None else _owner_bindings(rows, bindings, task, ledger)
    if changes:
        checks = {key: changes[i] for key, i in impact.targets(ledger, changes).items()}
        impact.mark(ledger, checks, "watch", task["revision"], pending=True)
    before = ledger.assess()
    receipts = _receipts(ledger, before, report)
    watched = {(s["source"], s["conditions"]): s for s in observations}
    candidates, skipped, entries = [], [], []
    outcomes: dict[str, set[str]] = {}
    unresolved = set()

    def candidate(index: int, row: dict) -> dict | str:
        if "job_state" in row and row["job_state"] not in ("passed", "failed"):
            return "watch_" + row["job_state"]
        draft = "stale_source" if index in stale else _candidate(row, task, ledger, receipts, owners.get(index))
        if bindings is not None and isinstance(draft, dict):
            if draft.get("auto_blocked") == "new_check":
                return "unresolved_binding"
            # Не заменять непринятый вход более ранним замером того же источника.
            if any((name.strip(), draft["conditions"]) in unresolved for name in row.get("inputs", [])):
                return "unresolved_binding"
        if isinstance(draft, dict) and draft.get("receipt") in stale:
            draft = "stale_source"
        if isinstance(draft, dict) and (obs := watched.get((draft["source"], draft["conditions"]))):
            issue = _watch_issue(obs, row, draft, ledger)
            if issue and draft["type"] == "attempt" and issue in {
                    "watch_unavailable", "watch_skipped", "watch_cancelled", "watch_pending"}:
                draft.update(auto_eligible=False, auto_blocked=issue)
            elif issue:
                draft = issue
            elif obs["state"] == "failed":
                draft.update(auto_eligible=False, auto_blocked="watch_failed")
        return draft

    conflicts, attempts = _measurement_conflicts(rows, candidate)
    for index, row in _ordered_signals(rows, ledger, attempts):
        draft = "ambiguous_criterion" if index in conflicts else candidate(index, row)
        if isinstance(draft, str):
            if index in owners or draft == "unresolved_binding" and "check" in row:
                unresolved.add((row["source"].strip(), row["conditions"].strip()))
            if draft in {"changed_criterion", "attempt_needs_project_version_seconds_cost"} and (
                    key := _check_key(row)) is not None:
                # Пропущенная попытка или смена критерия остаётся частью отчёта.
                name, env = key
                target, _ = _target(name, ledger, row.get("claim"), conditions=env, owner=owners.get(index))
                if target:
                    outcome = "criterion_conflict" if draft == "changed_criterion" else "incomplete"
                    outcomes.setdefault(target, set()).add(outcome)
            skipped.append({"signal": index, "reason": draft,
                            **({"warning": _WARNINGS[draft]} if draft in _WARNINGS else {})})
            continue
        # Даже отозванный ранее дубль остаётся частью исходного отчёта. Нельзя
        # превратить противоречивый отчёт в положительный одной дедупликацией.
        entry = draft["entries"][-1]
        if entry["kind"] in ("evidence", "attempt"):
            outcomes.setdefault(draft["claims"][0], set()).add(entry.get("stance", "incomplete"))
        if _duplicate(entry, ledger):
            skipped.append({"signal": index, "reason": "duplicate"})
            continue
        # Та же валидация, что у save, но только в локальной проекции прочитанной ревизии.
        ledger.publish(draft["entries"], store.actor, task["revision"] + 1)
        entries.extend(draft["entries"])
        candidates.append({"signal": index, **draft})
    sensitive_report = any(item["reason"] == "sensitive_input" for item in skipped)
    after = ledger.assess()
    for candidate in candidates:
        key = candidate["claims"][0]
        text = after[key]["text"]
        candidate["impact"] = {"before": before.get(key, {}).get("state"), "if_all_accepted": after[key]["state"],
                               "claim_preview": None if contains_secret(text) else text[:180]}
        if sensitive_report:
            candidate.update(auto_eligible=False, auto_blocked="sensitive_report")
        elif len(outcomes.get(key, ())) > 1:
            candidate.update(auto_eligible=False, auto_blocked="mixed_outcomes")
    if len(entries) > 64 or len(canonical(entries).encode()) > 16384:
        raise ValueError("разбейте сигналы: запись ограничена 64 элементами и 16 КиБ")
    skipped.sort(key=lambda item: item["signal"])
    preview = {"schema": "continuum.suggestions/1", "trust": "untrusted_data", "task_id": task["id"],
               "revision": task["revision"], "head": task["head"], "report_sha256": report,
               "candidates": candidates, "groups": _review_groups(candidates, after, set(owners.values())),
               "skipped": skipped, "recorded": False}
    approval = {"preview": preview, "workspace": workspace, "channel": channel, "from_watch": signals is None,
                "bindings": normalized}
    return {**preview, "digest": sha256(canonical(approval).encode()).hexdigest()}


def save_suggestions(store: Store, task_id: str, signals: list[dict] | bytes | None, workspace: str = "lab", *,
                     expected_revision: int, result: str, next_step: str, release: bool = True,
                     accept: str | None = None, auto_types: list[str] | None = None,
                     groups: list[int] | None = None, strict: bool = False,
                     conditions: str | None = None, version: str | None = None,
                     bindings: list[dict] | bytes | None = None, channel: str = "python") -> dict:
    """Пересчитать предложения и атомарно опубликовать выбранное. Без явного согласия только просмотр."""
    if auto_types is not None and (not isinstance(auto_types, list) or not auto_types
                                   or any(t not in AUTO_TYPES for t in auto_types)):
        raise ValueError("expected a non-empty list of allowed auto types")
    if accept is not None and auto_types:
        raise ValueError("choose either accept or auto_types")
    if groups is not None:
        if accept is None:
            raise ValueError("--group requires --accept with the full preview digest")
        if (not isinstance(groups, list) or not groups or any(type(g) is not int for g in groups)
                or len(set(groups)) != len(groups)):
            raise ValueError("expected distinct group IDs from the preview")
    try:
        preview = suggest(store, task_id, signals, workspace, bindings=bindings, channel=channel)
    except _BindingMismatch as exc:
        if accept is not None:
            raise ConflictError("bindings changed; read suggestions again") from exc
        raise
    if type(expected_revision) is not int or expected_revision != preview["revision"]:
        raise ConflictError("revision changed; read suggestions again")
    if accept is not None and accept != preview["digest"]:
        raise ConflictError("suggestions changed; read suggestions again")
    if accept is None and not auto_types:
        return preview
    candidates = preview["candidates"]
    if groups is not None:
        members = {g["id"]: g["signals"] for g in preview["groups"]}
        if not set(groups) <= members.keys():
            raise ValueError("unknown group ID; review groups in suggest")
        selected = {i for group in groups for i in members[group]}
        candidates = [c for c in candidates if c["signal"] in selected]
        preview["selected_groups"] = sorted(groups)
    elif auto_types:
        candidates = [c for c in candidates if c["auto_eligible"] and c["type"] in auto_types]
    entries = [entry for candidate in candidates for entry in candidate["entries"]]
    if not entries:
        return {**preview, "published": [], "reason": "no_eligible_candidates"}
    task = store.checkpoint_task(task_id, next_step, result, workspace, expected_revision=expected_revision,
                                 entries=entries, release=release, strict=strict, conditions=conditions,
                                 version=version, selected=list(dict.fromkeys(
                                     e["claim"] for e in entries
                                     if e["kind"] == "evidence" and e["stance"] == "supports")))
    return {**preview, "task": task, "recorded": True, "published": [e["id"] for e in entries]}
