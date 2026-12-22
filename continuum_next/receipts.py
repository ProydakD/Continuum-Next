"""Минимальная квитанция CI: только имя задания, окружение, версия и итог, без журналов."""
from __future__ import annotations

import json
import os
import re
from collections import Counter
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree

from .ledger import canonical, identifier, require_text, unique_fields
from .node_junit import node_counts
from .privacy import contains_secret

JOBS = ("test", "ci", "build", "deploy")
COMMIT = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
STATUSES = ("passed", "failed", "pending", "skipped", "cancelled", "unavailable")
_SCHEMA = "continuum.receipt/1"
PYTEST_COUNT = re.compile(r"([0-9]{1,9}) (passed|failed|skipped|errors?|xfailed|xpassed|deselected|warnings?|subtests? passed)(?=$|,| in )")


def add_parser(sub) -> None:
    p = sub.add_parser("receipt", help="свернуть результат CI или JUnit XML в локальную квитанцию для --watch")
    p.add_argument("--kind", choices=JOBS, required=True)
    p.add_argument("--job", required=True, help="имя проверки, как в манифесте")
    p.add_argument("--conditions", required=True, help="окружение проведённой проверки")
    p.add_argument("--commit", required=True, help="полный Git ID проверенной версии, не текущей ветки")
    result = p.add_mutually_exclusive_group(required=True)
    result.add_argument("--status", choices=STATUSES)
    result.add_argument("--junit", type=Path, help="исходный UTF-8 JUnit XML (до 16 МиБ)")
    p.add_argument("--exit-code", type=int, help="код процесса, создавшего JUnit; не запускает проверку")
    p.add_argument("--node-junit", action="store_true", help="проверить сводку Node JUnit (нужен --exit-code)")
    p.add_argument("--pytest-summary", help="сверить JUnit с последней строкой pytest при наличии подтестов")
    p.add_argument("--suite-digest", action="store_true", help="добавить отпечаток состава именованных тестов JUnit")
    p.add_argument("--artifact", type=Path, help="учесть SHA-256 артефакта вместо отпечатка XML")
    p.add_argument("--output", type=Path, help="записать результат в новый JSON (по умолчанию только stdout)")
    p.add_argument("--replace", action="store_true", help="можно обновить свою квитанцию той же проверки и среды")


def _name(node: ElementTree.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def pytest_counts(line: str) -> dict[str, int] | None:
    """Одна итоговая строка, без имён тестов и диагностик."""
    last = re.sub(r" in [0-9]+(?:\.[0-9]+)?s(?: \([0-9:]+\))?$", "", line.strip("= "))
    counts = {}
    for token in last.split(", "):
        count = PYTEST_COUNT.fullmatch(token)
        if not count or count[2] in counts:
            return None
        counts[count[2]] = int(count[1])
    for one, many in (("subtest passed", "subtests passed"), ("error", "errors"), ("warning", "warnings")):
        if one in counts and many in counts:
            return None
    return counts if any(counts.values()) else None


def _counts(node: ElementTree.Element, depth: int = 0, *, pytest_total: int | None = None) -> Counter:
    if depth > 32 or _name(node) not in ("testsuite", "testsuites"):
        raise ValueError("ожидается набор тестов JUnit")
    totals = Counter(tests=0, failures=0, errors=0, skipped=0)
    for child in node:
        kind = _name(child)
        if kind in ("testsuite", "testsuites"):
            totals.update(_counts(child, depth + 1, pytest_total=pytest_total))
        elif kind == "testcase":
            if pytest_total is not None and _name(node) != "testsuite":
                raise ValueError("в режиме pytest каждый testcase должен входить в единственный testsuite")
            totals["tests"] += 1
            tags = {_name(element) for element in child}
            if tags & {"error", "failure"}:
                # У одной проверки могут упасть и утверждение, и очистка окружения.
                totals["errors"] += int("error" in tags)
                totals["failures"] += int("failure" in tags)
            elif ("skipped" in tags or child.get("status", "run") not in ("run", "passed", "success")
                  or child.get("result", "completed") not in ("completed", "passed", "success")
                  or tags - {"system-out", "system-err", "properties"}):
                totals["skipped"] += 1
        elif kind not in ("properties", "system-out", "system-err"):
            raise ValueError("неизвестный раздел JUnit")
    for field, measured in totals.items():
        declared = node.get(field)
        if pytest_total is not None and field == "tests":
            measured = pytest_total
        if declared is not None and declared != str(measured):
            raise ValueError("счётчики JUnit не совпадают с testcases")
    return totals


def _pytest_suite(root: ElementTree.Element, summary: str) -> Counter:
    # pytest может включить успешные подтесты в tests без отдельных testcase.
    # Не угадываем их количество по разнице и не принимаем усечённый XML.
    suites = [node for node in root.iter() if _name(node) == "testsuite"]
    stats = pytest_counts(require_text(summary, "pytest-summary", 500))
    if (len(suites) != 1 or not {"tests", "failures", "errors", "skipped"} <= suites[0].attrib.keys()
            or not stats or {"deselected", "xfailed", "xpassed"}.intersection(stats)):
        raise ValueError("нужны один полный набор JUnit и итоговая строка того же запуска pytest")
    passed = stats.get("passed", 0)
    subtests = stats.get("subtests passed", stats.get("subtest passed", 0))
    expected = {"failures": stats.get("failed", 0), "errors": stats.get("errors", stats.get("error", 0)),
                "skipped": stats.get("skipped", 0)}
    total = passed + subtests + sum(expected.values())
    counts = _counts(root, pytest_total=total)
    # Неуспешный подтест может дать failure в строке родителя, при этом pytest
    # ещё и учитывает завершившийся родительский вызов в собственном passed.
    extra = total - subtests - counts["tests"]
    if (not counts["tests"] or not 0 <= extra <= counts["failures"]
            or any(counts[k] != v for k, v in expected.items())):
        raise ValueError("сводка pytest не совпадает с testcases JUnit")
    counts["subtests_passed"] = subtests
    return counts


def _suite_digest(root: ElementTree.Element) -> str:
    """Мультимножество имён. Большое имя набора хешируем один раз, не повторяем для каждого теста."""
    cases = []
    stable_ids = set()

    def visit(node: ElementTree.Element, parent: str) -> None:
        if _name(node) == "testsuite":
            parent = sha256(canonical([parent, node.get("name", "")]).encode()).hexdigest()
        for child in node:
            if _name(child) in ("testsuite", "testsuites"):
                visit(child, parent)
            elif _name(child) == "testcase":
                name = child.get("name", "")
                if not name.strip():
                    raise ValueError("--suite-digest требует name у каждого testcase")
                identity = [parent, child.get("classname", ""), name]
                if "continuum-id" in child.attrib:
                    key = identifier(child.attrib["continuum-id"])
                    if key in stable_ids:
                        raise ValueError("неоднозначный continuum-id в JUnit; проверьте набор")
                    stable_ids.add(key)
                    identity = ["continuum-id", key]
                cases.append(sha256(canonical(identity).encode()).digest())

    visit(root, "")
    digest = sha256(b"continuum.junit-suite/1")
    for case in sorted(cases):
        digest.update(case)
    return digest.hexdigest()


def _junit(path: Path, summary: str | None = None, *, suite_digest: bool = False, node: bool = False) -> dict:
    if not path.is_file():
        raise ValueError("ожидается файл JUnit")
    with path.open("rb") as stream:
        raw = stream.read(16 * 1024 * 1024 + 1)
    if len(raw) > 16 * 1024 * 1024:
        raise ValueError("JUnit превышает 16 МиБ")
    xml = raw.decode("utf-8-sig")
    if "\x00" in xml or "<!DOCTYPE" in xml or "<!ENTITY" in xml:
        raise ValueError("JUnit: допустим только UTF-8 без DTD")
    try:
        if node:
            parser = ElementTree.XMLParser(target=ElementTree.TreeBuilder(insert_comments=True))
            root = ElementTree.fromstring(xml, parser)
            counts = node_counts(root)
        else:
            root = ElementTree.fromstring(xml)
            counts = _pytest_suite(root, summary) if summary is not None else _counts(root)
    except ElementTree.ParseError as exc:
        raise ValueError("неполный или некорректный JUnit XML") from exc
    # Пропуски и сбои окружения не отменяют уже полученный отрицательный результат.
    # Это сигнал для разбора, не автоматический отзыв вывода.
    if counts["failures"]:
        status = "failed"
    elif not counts["tests"] or counts["errors"]:
        status = "unavailable"
    elif counts["cancelled"]:
        status = "cancelled"
    elif counts["skipped"] or counts["todo"]:
        status = "skipped"
    else:
        status = "passed"
    receipt = {"status": status, "counts": dict(counts), "artifact_sha256": sha256(raw).hexdigest()}
    if suite_digest:
        if not counts["tests"] or counts["subtests_passed"]:
            raise ValueError("--suite-digest требует непустой набор без неименованных подтестов")
        receipt.update(suite_sha256=_suite_digest(root), artifact_kind="junit")
    return receipt


def _write(path: Path, row: dict, replace: bool) -> None:
    if path.is_symlink():
        raise ValueError("квитанция не должна быть ссылкой")
    update = path.exists()
    if update:
        if not replace or not path.is_file() or path.stat().st_size > 65536:
            raise ValueError("файл уже существует; для обновления квитанции укажите --replace")
        try:
            previous = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
        except (ValueError, RecursionError) as exc:
            raise ValueError("отказ от замены: ожидалась квитанция Continuum") from exc
        identity = ("schema", "kind", "job", "environment")
        if not isinstance(previous, dict) or any(row[k] != previous.get(k) for k in identity):
            raise ValueError("отказ от замены: не квитанция этой проверки и среды")
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            stream.write((canonical(row) + "\n").encode())
        if update:
            os.replace(temp, path)
        else:
            os.link(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def execute(args) -> dict:
    job = require_text(args.job, "job", 500)
    environment = require_text(args.conditions, "conditions", 500)
    if not COMMIT.fullmatch(args.commit) or any(contains_secret(s) for s in (job, environment)):
        raise ValueError("нужны полный Git ID и несекретные параметры проверки")
    row = {"schema": _SCHEMA, "kind": args.kind, "job": job, "environment": environment, "commit": args.commit}
    if args.node_junit and (not args.junit or args.exit_code is None or args.pytest_summary is not None):
        raise ValueError("--node-junit требует --junit и --exit-code без --pytest-summary")
    if args.exit_code is not None and not args.junit:
        raise ValueError("--exit-code требует --junit")
    if args.pytest_summary is not None and not args.junit:
        raise ValueError("--pytest-summary требует --junit")
    if args.suite_digest and not args.junit:
        raise ValueError("--suite-digest требует --junit")
    if args.junit:
        row.update(_junit(args.junit, args.pytest_summary, suite_digest=args.suite_digest, node=args.node_junit))
        if args.exit_code is not None:
            row["exit_code"] = args.exit_code
            if args.exit_code and row["status"] not in ("failed", "cancelled"):
                row["status"] = "unavailable"
    else:
        row["status"] = args.status
    if args.artifact:
        if not args.artifact.is_file():
            raise ValueError("ожидается файл артефакта")
        with args.artifact.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        if args.suite_digest:
            if args.artifact.samefile(args.junit) or digest == row["artifact_sha256"]:
                raise ValueError("--artifact должен отличаться от отчёта JUnit и его копии")
            row["artifact_kind"] = "file"
        row["artifact_sha256"] = digest
    if args.output:
        if any(source and source.resolve() == args.output.resolve() for source in (args.artifact, args.junit)):
            raise ValueError("квитанция и исходный отчёт должны быть разными файлами")
        _write(args.output, row, args.replace)
    elif args.replace:
        raise ValueError("--replace требует --output")
    return row
