"""Явный профиль репортёра node --test (проверен на Node 24)."""
from collections import Counter
import re
from xml.etree import ElementTree

_FIELDS = ("tests", "suites", "pass", "fail", "cancelled", "skipped", "todo", "duration_ms")


def _footer(root: ElementTree.Element) -> dict[str, int]:
    if root.tag != "testsuites" or root.attrib or len(root) < len(_FIELDS):
        raise ValueError("нужен полный отчёт Node JUnit")
    stats = {}
    for key, node in zip(_FIELDS, root[-len(_FIELDS):]):
        number = r"[0-9]{1,12}" if key != "duration_ms" else r"[0-9]+(?:\.[0-9]+)?"
        match = re.fullmatch(key + " (" + number + ")", (node.text or "").strip())
        if node.tag is not ElementTree.Comment or not match:
            raise ValueError("нужна итоговая сводка Node JUnit")
        if key != "duration_ms":
            stats[key] = int(match[1])
    del root[-len(_FIELDS):]
    return stats


def _case(node: ElementTree.Element) -> str:
    if (node.tag != "testcase" or not node.get("name")
            or node.attrib.keys() - {"name", "classname", "time", "failure", "file"}):
        raise ValueError("неизвестный формат теста Node JUnit")
    tags = [child.tag for child in node]
    failure = node.find("failure")
    if "failure" in node.attrib and failure is None:
        raise ValueError("неполное описание сбоя Node JUnit")
    if not tags:
        return "pass"
    if tags == ["failure"]:
        process_failed = (failure.get("type") == "testCodeFailure"
                          and failure.get("message") == "test failed"
                          and re.search(r"\bexitCode: [0-9]+, signal:", failure.text or ""))
        if failure.get("type") == "hookFailed" or process_failed:
            return "error"
        return "cancelled" if failure.get("type") in ("cancelledByParent", "testTimeoutFailure") else "fail"
    if tags in (["skipped"], ["skipped", "failure"]):
        kind = node[0].get("type")
        if kind == "todo":
            return "todo"
        if kind == "skipped" and failure is None:
            return "skipped"
    raise ValueError("неизвестный исход теста Node JUnit")


def node_counts(root: ElementTree.Element) -> Counter:
    expected = _footer(root)
    observed = Counter()

    def visit(node: ElementTree.Element, depth: int) -> tuple[bool, bool]:
        if node.tag != "testsuite":
            result = _case(node)
            # У пустого describe тоже стоит testcase, но в tests его нет.
            if not expected["tests"] and result in ("pass", "skipped"):
                observed["suites"] += 1
            else:
                observed[result] += 1
                observed["tests"] += 1
            return node.find("failure") is not None, node.find("skipped") is not None
        if depth > 32:
            raise ValueError("слишком много уровней Node JUnit")
        observed["suites"] += 1
        counts = Counter(tests=len(node), errors=0, disabled=0, failures=0, skipped=0)
        for child in node:
            failed, skipped = visit(child, depth + 1)
            counts["failures"] += failed
            counts["skipped"] += skipped
        if any(node.get(key) != str(value) for key, value in counts.items()):
            raise ValueError("счётчики набора Node не совпадают с testcases")
        # Два сбоя внутри describe — один проблемный ребёнок у родителя.
        return bool(counts["failures"]), bool(counts["skipped"])

    for child in root:
        visit(child, 1)
    # Node включает в fail сбой процесса или beforeEach/afterEach, даже когда
    # основное условие не проверялось. В квитанции это ошибка окружения.
    expected["fail"] -= observed["error"]
    if any(observed[key] != value for key, value in expected.items()):
        raise ValueError("сводка Node не совпадает с testcases")
    return Counter(tests=observed["tests"], errors=observed["error"], failures=observed["fail"],
                   skipped=observed["skipped"], cancelled=observed["cancelled"], todo=observed["todo"])
