"""Выполняется ТОЛЬКО внутри bridge.check; результат — конечный алфавит."""
import json
from sqlfluff.core import FluffConfig, Linter


def inspect(case):
    opts = {"dialect": SPEC["dialect"]}
    if SPEC.get("rule"):
        opts["rules"] = SPEC["rule"]
    worker = Linter(config=FluffConfig(configs=SPEC.get("configs", {}), overrides=opts))
    sql = case[0]
    if SPEC["mode"] == "repair":
        rule = SPEC["rule"]
        issues = worker.lint_string(sql, fix=False).get_violations()
        if any(v.rule_code() != rule or "exception" in v.desc().lower() for v in issues):
            return "invalid"
        output = worker.lint_string(sql, fix=True).fix_string()[0]
        if len(case) == 1:
            return "clean" if not issues and output == sql else "unexpected"
        if not issues:
            return "silent"
        if worker.lint_string(output,fix=False).get_violations():
            return "warning"
        if worker.lint_string(output,fix=True).fix_string()[0] != output:
            return "unstable"
        if output == case[1]:
            return "canonical"
        return "alternate" if output == case[2] else "different"
    result = worker.parse_string(sql)
    issues = result.violations if hasattr(result,"violations") else result[1]
    if issues:
        if all(type(issue).__name__ in ("SQLLexError", "SQLParseError")
               or issue.rule_code() in ("PRS", "LXR") for issue in issues):
            return "rejected"
        return "unexpected"
    tree = result.tree if hasattr(result, "tree") else result[0]
    if not tree or tree.raw != sql or list(tree.recursive_crawl("unparsable")):
        return "loss"
    def contains(kind, raw):
        return any(n.raw.strip().upper()==raw.upper() for n in tree.recursive_crawl(kind))
    first = contains(case[1],case[2])
    second = contains(case[3],case[4])
    return "both" if first and second else "first" if first else "second" if second else "neither"


def safe(t):
    try:
        return inspect(t)
    except Exception:
        return "error"


print("DETAIL:" + json.dumps([safe(c) for c in SPEC["checks"]]))
