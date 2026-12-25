"""III: неизменяемые входные проекции. Не импортирует судью или историю сессии."""

import json
from contextlib import ExitStack
from pathlib import Path

from .forms import CHOICE, MODELS, TEXTS, as_text, compact, compatible, derive
from .plans import (ORDER_SEED, SELECTION, assignments, digest, file_hash, ordered,
                    read_lines, save, validate_blocks)

BRANCHES = ("TXT", "RAW", "ONE", "TXT_RULE", "FULL", "ADAPTIVE", "EMPTY", "NOISE", "SQL")


def select_one(view):
    """Ранжировать по совпадению, не по значению или расположению изменённой записи."""
    def rank(row):
        return (not compatible(view, row), not row["active"], row["scope"] != view["scope"],
                row["version"] != view["version"], row["input"] not in view["inputs"], row["id"])
    return min(view["history"], key=rank)


def route(view):
    if len(view["inputs"]) != 1:
        return "FULL", "composition"
    if sum(compatible(view, row) for row in view["history"]) != 1:
        return "FULL", "missing_or_ambiguous"
    return "ONE", "unique_active_exact"


def noise(view):
    """Сохранить размер и схему; не переносить значения или ссылки из истории."""
    rows = []
    for i, original in enumerate(view["history"]):
        seed = [view["domain"], view["scope"], view["version"], i]
        fields = {name: digest([seed, name])[:len(original[name])]
                  for name in ("id", "input", "version", "scope")}
        if fields["scope"] == view["scope"]:
            raise ValueError("noise scope collision")
        value = int(digest(seed), 16) % len(view["probes"])
        rows.append(dict(**fields, active=original["active"], value=value))
    return rows


def text_rule(projection, style):
    rule = projection["rule"]
    text = as_text(projection["history"], style)
    if rule is None:
        summary = "недостаточно данных для выбора."
    else:
        summary = f"проба {rule['probe']}; опоры по порядку: {', '.join(rule['supports'])}."
    return f"{text}\nВывод на ревизии {projection['revision']}: {summary}"


def present(view, full, sql, style):
    """Структурированные представления FULL и SQL строятся по своим снимкам."""
    choice, reason = route(view)
    one = select_one(view)
    irrelevant = noise(view)
    texts = dict(TXT=as_text(view["history"], style), RAW=compact(view["history"]),
                 ONE=compact([one]), TXT_RULE=text_rule(full, style),
                 FULL=compact(full), SQL=compact(sql), EMPTY="[]", NOISE=compact(irrelevant))
    texts["ADAPTIVE"] = texts[choice]
    ids = {branch: [row["id"] for row in view["history"]] for branch in texts}
    ids.update(ONE=[one["id"]], NOISE=[row["id"] for row in irrelevant], EMPTY=[])
    ids["ADAPTIVE"] = ids[choice]
    return texts, dict(choice=choice, reason=reason, visible_ids=ids)


def projections(source, out, rows):
    history = out.with_name(out.name + ".history")
    manifest = json.loads((history / "manifest.json").read_bytes())
    comparison = history / "comparison.jsonl"
    if (manifest["source_sha256"] != file_hash(source)
            or manifest["builder"] != file_hash(Path(__file__).with_name("history.py"))
            or manifest["comparison_sha256"] != file_hash(comparison)
            or manifest["timings_sha256"] != file_hash(history / "timings.jsonl")
            or manifest["equal_mirrors"] != len(rows) * 2):
        raise ValueError("stale comparison record")
    for (identity, view), item in zip(ordered(rows), read_lines(comparison), strict=True):
        if (any(item[key] != value for key, value in identity.items())
                or item["input_sha256"] != digest(view) or item["full"] != item["sql"]):
            raise ValueError(f"unmatched snapshot: {identity}")
        full = item["full"]["projection"]
        if full["history"] != view["history"] or full["rule"] != derive(view):
            raise ValueError(f"invalid projection: {identity}")
        yield identity, view, full, item["sql"]["projection"]


def read_selection(path, phase, source):
    selection = json.loads(path.read_bytes())
    styles = selection["styles"]
    if (selection["criterion"] != SELECTION or styles.keys() != MODELS.keys()
            or any(style not in TEXTS for style in styles.values())):
        raise ValueError("missing or invalid selection")
    if phase != "dev":
        if not selection["complete"] or selection["stage"] != "tune":
            raise ValueError("unconfirmed TXT choice")
        if (phase == "check") != (selection["source_sha256"] == file_hash(source)):
            raise ValueError("wrong check/final source")
    return selection


def build_plan(source, out, phase, selection_path):
    selection = read_selection(selection_path, phase, source)
    rows = list(read_lines(source))
    blocks = validate_blocks(rows)
    out.mkdir(parents=True, exist_ok=False)
    count = 0
    with ExitStack() as stack:
        def writer(name):
            return stack.enter_context((out / name).open("x", encoding="utf-8", newline="\n"))

        rules = writer("rules.jsonl")
        audits = writer("visibility.jsonl")
        queue = writer("assignments.jsonl")
        for identity, view, full, sql in projections(source, out, rows):
            variants = {}
            rules.write(compact(dict(**identity, rule=full["rule"])) + "\n")
            for role, style in selection["styles"].items():
                texts, visibility = present(view, full, sql, style)
                audit = dict(**identity, role=role, style=style, revision=full["revision"],
                             **visibility, presentation_sha256={k: digest(v) for k, v in texts.items()})
                audits.write(compact(audit) + "\n")
                for name in BRANCHES:
                    # В check выбранный TXT — то же назначение из tune, не новая оплата.
                    if phase != "check" or name != "TXT":
                        variants[role, name] = texts[name]
            for row in assignments(identity, view, variants):
                queue.write(compact(row) + "\n")
                count += 1
    files = ("__init__.py", "__main__.py", "forms.py", "plans.py", "history.py", "branches.py")
    hashes = {name: file_hash(Path(__file__).with_name(name)) for name in files}
    plan = dict(series=f"III-{phase}-v1", stage=phase, builder=digest(hashes), contracts={"choice": CHOICE})
    save(out / "plan.json", [plan])
    save(out / "selection.json", [selection])
    comparison = out.with_name(out.name + ".history") / "comparison.jsonl"
    manifest = dict(phase=phase, source_sha256=file_hash(source), scripts=hashes, builder=plan["builder"],
                    order_seed=ORDER_SEED, selection=SELECTION, formats=TEXTS, blocks=blocks,
                    projects=len(rows), assignments=count, rules_sha256=file_hash(out / "rules.jsonl"),
                    plan_sha256=file_hash(out / "plan.json"), assignments_sha256=file_hash(out / "assignments.jsonl"),
                    visibility_sha256=file_hash(out / "visibility.jsonl"),
                    comparison_sha256=file_hash(comparison), selection_sha256=file_hash(out / "selection.json"))
    save(out / "manifest.json", [manifest])
    return manifest
