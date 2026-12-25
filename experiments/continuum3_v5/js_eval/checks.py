"""Проверка фактического прогона и функциональных результатов вне Node-процесса."""

import json
import re

from .sandbox import canonical, digest


def transcript(text):
    """Сохраняем имена тестов, все счётчики и порядок. Убираем лишь замеры времени."""
    text = re.sub(r" \([0-9.]+(?:ms|s)\)", "", text)
    text = re.sub(r"tests passed in [0-9.]+ (?:ms|secs?\.)", "tests passed", text)
    text = re.sub(r"Finished in [0-9.]+ milliseconds?\.", "Finished.", text)
    text = re.sub(r"(?m)^ℹ duration_ms [0-9.]+$", "", text)
    return digest(text.encode())


def passed_count(kind, text):
    """Возвращает ноль и при exit=0, если счётчики неполны или есть ошибки."""
    if kind == "big":
        rows = re.findall(r"(?m)^ Testing [^\n]+?\.\.\. (\d+) of (\d+) tests passed in ", text)
        total = re.findall(r"(?m)^ In total, (\d+) of (\d+) tests passed in ", text)
        n = sum(int(a) for a, _ in rows)
        if total == [(str(n), str(n))] and all(a == b for a, b in rows):
            return n
    elif kind == "qunit":
        rows = re.findall(r"(?m)^ +PASS: (\d+) +FAIL: (\d+) +TOTAL: (\d+)\s*$", text)
        if len(rows) == 1 and rows[0][0] == rows[0][2] and rows[0][1] == "0":
            return int(rows[0][0])
    elif kind in ("mocha", "mocha_one_pending"):
        rows = re.findall(r"(?m)^ +(\d+) passing(?: |$)", text)
        pending = re.findall(r"(?m)^ +(\d+) pending$", text)
        expected = ["1"] if kind == "mocha_one_pending" else []
        if len(rows) == 1 and pending == expected and not re.search(r"\d+ failing", text):
            return int(rows[0])
    elif kind == "node":
        rows = re.findall(r"(?m)^ℹ (tests|pass|fail|cancelled|skipped|todo) (\d+)$", text)
        counts = dict(rows)
        if (len(rows) == len(counts) == 6 and counts["tests"] == counts["pass"]
                and all(counts[key] == "0" for key in ("fail", "cancelled", "skipped", "todo"))):
            return int(counts["pass"])
    return 0


def runner_ok(config, result):
    text = result["stdout"]
    result["passed"] = passed_count(config["kind"], text)
    result["transcript"] = transcript(text)
    return (result["exit_code"] == 0 and result["passed"] == config["count"] > 0
            and result["transcript"] == config["transcript"]
            and result["stderr_sha256"] == config["stderr_sha256"])


def matches(actual, expected):
    if "error_pattern" not in expected:
        return canonical(expected) == canonical(actual)
    return (isinstance(actual, dict) and isinstance(actual.get("error"), str)
            and re.search(expected["error_pattern"], actual["error"], flags=re.I) is not None
            and not (expected.get("exclude") and re.search(expected["exclude"], actual["error"], flags=re.I)))


def probes_ok(probes, result):
    if result["exit_code"] != 0 or result["stderr"] or not probes:
        return False
    try:
        values = json.loads(result["stdout"])
        if not isinstance(values, list) or len(values) != len(probes):
            return False
        result["checks"] = [matches(value, check["expected"]) for value, check in zip(values, probes)]
        return all(result["checks"])
    except (ValueError, RecursionError):
        return False


def render_template(template, base):
    """Подставляем только исходные константы таблиц; исполняем результат лишь в Docker."""
    values = {}
    version = re.search(r"'version': '([0-9.]+)'", base).group(1)
    values["version"] = version
    for key, text in re.findall(r"(?m)^\s*var (\w+) = (.*);$", base):
        if key == "regexDecode":
            # Пять зависимых регулярных выражений опубликованы уже объединёнными.
            template = re.sub(r"<%=\s*regexNamedReferenceSource\s*%>\|<%=\s*regexLegacyReferenceSource\s*%>"
                              r"\|<%=\s*regexDecimalEscapeSource\s*%>\|<%=\s*regexHexadecimalEscapeSource\s*%>"
                              r"\|<%=\s*regexAmbiguousAmpersand\s*%>", lambda _: text[1:-2], template)
        elif key.startswith("regex"):
            values[key] = text[1:text.rfind("/")]
        else:
            values[key] = text
    values["regexAstralSymbol"] = values["regexAstralSymbols"]
    values["regexInvalidRawCodePoints"] = values["regexInvalidRawCodePoint"]
    values["decodeMapOverrides"] = values["decodeMapNumeric"]
    return re.sub(r"<%=\s*(\w+)\s*%>", lambda m: values.get(m[1], m[0]), template)
