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
            or node.attrib.keys() - {"name", "classname", "time", "failure"}):
        raise ValueError("неизвестный формат теста Node JUnit")
    tags = [child.tag for child in node]
    failure = node.find("failure")
    if "failure" in node.attrib and failure is None:
        raise ValueError("неполное описание сбоя Node JUnit")
    if not tags:
        return "pass"
    if tags == ["failure"]:
        return "cancelled" if failure.get("type") == "cancelledByParent" else "fail"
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
    for child in root:
        if child.tag != "testsuite":
            result = _case(child)
            # У пустого describe в отчёте тоже стоит testcase, но в tests его нет.
            if not expected["tests"] and result in ("pass", "skipped"):
                observed["suites"] += 1
            else:
                observed[result] += 1
                observed["tests"] += 1
            continue
        observed["suites"] += 1
        counts = Counter(tests=len(child), errors=0, disabled=0, failures=0, skipped=0)
        for case in child:
            observed[_case(case)] += 1
            observed["tests"] += 1
            counts["failures"] += case.find("failure") is not None
            counts["skipped"] += case.find("skipped") is not None
        if any(child.get(key) != str(value) for key, value in counts.items()):
            raise ValueError("счётчики набора Node не совпадают с testcases")
    if any(observed[key] != value for key, value in expected.items()):
        raise ValueError("сводка Node не совпадает с testcases")
    return Counter(tests=observed["tests"], errors=0, failures=observed["fail"],
                   skipped=observed["skipped"], cancelled=observed["cancelled"], todo=observed["todo"])
