"""Выполняется ТОЛЬКО внутри bridge.check; sqlfluff не импортируется хостом."""
import json
from sqlfluff.core import FluffConfig, Linter


def field(obj, name):
    attr = getattr(obj, name)
    return attr() if callable(attr) else attr


def parsed(worker, text):
    result = worker.parse_string(text)
    issues = result.violations if hasattr(result, "violations") else result[1]
    if issues:
        if all(type(issue).__name__ in ("SQLLexError", "SQLParseError")
               or issue.rule_code() in ("PRS", "LXR") for issue in issues):
            return "reject", None
        return "unexpected", None
    tree = result.tree if hasattr(result, "tree") else result[0]
    if tree is None or tree.raw != text:
        return "loss", None
    if list(tree.recursive_crawl("unparsable")):
        return "unparsed", None
    if not any(n.raw.strip() for n in tree.recursive_crawl("statement", "select_statement")):
        return "empty", None
    return "accept", tree


def evaluate(item):
    sql = item["sql"]
    rule = item.get("rule")
    args = {"dialect": item["dialect"]}
    if rule:
        args["rules"] = rule
    worker = Linter(config=FluffConfig(configs=item.get("configs", {}), overrides=args))
    if not rule:
        state, tree = parsed(worker, sql)
        if tree and item.get("type"):
            token = item["type"].upper()
            for node in tree.recursive_crawl("function"):
                if not node.raw.upper().startswith("CONVERT"):
                    continue
                types = {s.raw.upper() for s in node.recursive_crawl("data_type")}
                fields = {s.raw.upper() for s in node.recursive_crawl("column_reference")}
                if token in types and token not in fields:
                    return "typed"
        return state

    def lint(text):
        issues = list(worker.lint_string(text, fix=False).get_violations())
        if any(v.rule_code() != rule or "exception" in v.desc().lower()
               or "traceback" in v.desc().lower() for v in issues):
            raise ValueError("unexpected lint diagnostic")
        return issues

    def fix(text):
        return worker.lint_string(text, fix=True).fix_string()[0]

    issues = lint(sql)
    if not issues:
        return "clean" if fix(sql) == sql else "changed"
    if "anchor" in item:
        coords = [[field(i, "line_no"), field(i, "line_pos")] for i in issues]
        return "anchored" if coords == item["anchor"] else "displaced"
    if "fixed" in item:
        out = fix(sql)
        if out == item["fixed"] and not lint(out) and fix(out) == out:
            return "fixed"
        return "unfixed" if out == sql else "different"
    return "warning"


def measure(item):
    try:
        return evaluate(item)
    except Exception as exc:
        return "error:" + type(exc).__name__


print("DIAG:" + json.dumps([measure(case) for case in CASES]))
