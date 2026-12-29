"""Closed observable probes: only the frozen bridge executes the linter. No eval of test inputs."""
from collections import Counter
import re
from p05_scope import bridge, demand, digest

COORD = re.compile(
    r"(?:\bline\s+(\d+)\s*[,;:]?\s*(?:col(?:umn)?\.?)\s*(\d+)\b)"
    r"|(?:\b(\d+):(\d+)\b)", re.I)


def check_fix(code, diag, expectation):
    wanted = expectation["fixes"] if "fixes" in expectation else [expectation["fix"]]
    fix = diag.get("fix")
    result = None
    if fix is not None:
        if not isinstance(fix, dict) or not isinstance(fix.get("text"), str):
            return "technical", "fix_structure"
        bounds = fix.get("range")
        if not isinstance(bounds, list) or len(bounds) != 2 or not all(type(v) is int for v in bounds):
            return "technical", "fix_structure"
        start, end = bounds
        # ESLint offsets are UTF-16 code units, not Python code points.
        raw = code.encode("utf-16-le")
        if not (0 <= start <= end <= len(raw) // 2):
            return "technical", "fix_range"
        try:
            result = (raw[:2*start] + fix["text"].encode("utf-16-le") + raw[2*end:]).decode("utf-16-le")
        except UnicodeError:
            return "technical", "fix_utf16"
    if result in wanted:
        return None
    if result is None:
        return "fail", "missing_fix"
    if result in expectation.get("reject", []):
        return "fail", "incorrect_fix"
    # Unknown but potentially equivalent transformations need human evaluation, not exact-match rejection.
    return "review", "unclassified_fix"


def check_origin(message, wanted):
    found = {tuple(int(d) for d in m.groups() if d) for m in COORD.finditer(message)}
    if tuple(wanted) in found:
        return None
    if found or not re.search(r"\d", message):
        return "fail", "origin"
    return "review", "unclassified_location"


def check_case(case, answers):
    inputs, want = case["inputs"], case["expected"]
    if any(d.get("fatal") or d.get("ruleId") != inputs["rule"] or
           not isinstance(d.get("message"), str) or "Definition for rule" in d["message"]
           for d in answers):
        return [("technical", "parse_or_config")]
    if len(answers) != want["count"]:
        return [("fail", "count")]
    if not answers:
        return []
    answer, = answers
    issues = [("fail", k) for k in ("line", "column", "endLine", "endColumn")
              if k in want and answer.get(k) != want[k]]
    if "fix" in want or "fixes" in want:
        issues.append(check_fix(inputs["code"], answer, want))
    if "origin" in want:
        issues.append(check_origin(answer["message"], want["origin"]))
    return [v for v in issues if v]


def assess_observations(cases, results):
    demand(len(results) == len(cases) > 0, "missing observations")
    issues = []
    for case_number, (case, answers) in enumerate(zip(cases, results, strict=True), 1):
        for status, reason in check_case(case, answers):
            issues.append(dict(case=case_number, tag=case["tag"], status=status, reason=reason))
    states = Counter(r["status"] for r in issues)
    status = next((name for name in ("technical", "fail", "review") if states[name]), "pass")
    return dict(status=status, total=len(cases), observed=digest(results), issues=issues)


def observe(key, edits, cases):
    try:
        results = bridge.verify_cases(key, edits, [case["inputs"] for case in cases])
    except bridge.CandidateError:
        return dict(status="technical", total=len(cases), observed=None,
                    issues=[dict(case=None, tag=None, status="technical", reason="candidate_execution")])
    return assess_observations(cases, results)
