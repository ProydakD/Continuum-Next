"""Процедура держателя закрытого среза. Порядок задаётся внешней регистрацией."""

import json
from pathlib import Path

from . import decisions, migrations, provenance, retrieval
from .encoding import canonical, digest
from .journal import replay


def _write(path, value):
    with path.open("xb") as stream:
        stream.write(canonical(value))
    return digest(value)


def _identity(row):
    return {name: row[name] for name in ("series", "project", "case", "arm")}


def _registration(tasks):
    plan = [{**_identity(task), "input_sha256": digest(task)} for task in tasks]
    if not plan or len({canonical(_identity(row)) for row in plan}) != len(plan):
        raise ValueError("empty or duplicated assignment")
    return plan


def register(folder: Path, tasks: list) -> str:
    """До запуска: задачи и истину держит судья, в реестре только их отпечатки."""
    return _write(folder / "plan.json", _registration(tasks))


def _read(path, expected):
    encoded = path.read_bytes()
    value = json.loads(encoded)
    if canonical(value) != encoded or digest(value) != expected:
        raise ValueError("bytes differ from the frozen commitment")
    return value


def _validate(plan, answers):
    if [_identity(row) for row in plan] != [_identity(row) for row in answers]:
        raise ValueError("assignment mismatch: use explicit null for a missing answer")
    if any("answer" not in row for row in answers):
        raise ValueError("answer field missing")


def seal(folder: Path, plan_sha256: str, answers: list) -> str:
    """Закрыть ответы разом. Сохранять возвращённый хеш отдельно до выпуска."""
    plan = _read(folder / "plan.json", plan_sha256)
    _validate(plan, answers)
    return _write(folder / "sealed.json", {"plan_sha256": plan_sha256, "answers": answers})


def _assess(task, answer):
    series, visible, hidden = task["series"], task["visible"], task["hidden"]
    if series == "I":
        return provenance.judge(visible, hidden, answer)
    if series == "II":
        expected = replay(visible["commands"])
        return {"success": canonical(expected) == canonical(answer), "reference_sha256": digest(expected)}
    if series == "III":
        return migrations.judge(visible, hidden["routes"][visible["object"]], answer)
    if series == "V":
        proof = retrieval.certificate(visible["events"], visible["query"])
        return retrieval.judge(proof, answer)
    if series == "VI":
        return decisions.judge(visible, hidden, answer)
    raise ValueError("series outside oracle scope")


def release(folder: Path, tasks: list, plan_sha256: str, sealed_sha256: str) -> str:
    """Только у держателя: переоткрыть обе фиксации, затем выпустить все результаты."""
    plan = _read(folder / "plan.json", plan_sha256)
    sealed = _read(folder / "sealed.json", sealed_sha256)
    if _registration(tasks) != plan or sealed["plan_sha256"] != plan_sha256:
        raise ValueError("wrong task contents or sealed plan")
    _validate(plan, sealed["answers"])
    rows = [{**_identity(task), "verdict": _assess(task, row["answer"])}
            for task, row in zip(tasks, sealed["answers"], strict=True)]
    return _write(folder / "verdicts.json", {"sealed_sha256": sealed_sha256, "rows": rows})
