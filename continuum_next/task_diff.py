"""Разница исторических срезов без пересказа старых текстов."""
from __future__ import annotations

from typing import NamedTuple

from .applicability import evaluate
from .ledger import Ledger


class Snapshot(NamedTuple):
    task: dict
    claims: dict
    evidence: dict
    conflicts: set[tuple[str, str]]
    target: dict | None
    applicability: dict


def snapshot(task: dict, ledger: Ledger, *, target: dict | None = None) -> Snapshot:
    # При переиздании правила идентификаторы могут использоваться повторно.
    applicability = {}
    if target is None:
        states = ledger.assess()
    else:
        # Продолжение истории меняет ledger. Сохраняем решения до следующего события.
        packet = ledger.packet(task)
        states = {c["id"]: c for c in packet["claims"]}
        for key, row in evaluate(packet, legacy_selection=True, **target).items():
            decision = {"usable": row["usable"], "reasons": row["reasons"]}
            if not row["usable"]:
                decision["example_path"] = row["example_path"]
            applicability[key] = decision
    claims = {key: {"state": c["state"], "published": c["revision"], "blocked_by": c["blocked_by"],
                    "support_sources": c["support_sources"], "counter_sources": c["counter_sources"]}
              for key, c in states.items()}
    # При устаревшем основании связь может быть односторонней.
    conflicts = {(key, other) for key, c in states.items() for other in c["conflicts_with"]}
    return Snapshot(task.copy(), claims, _evidence(ledger), conflicts, target, applicability)


def _evidence(ledger: Ledger) -> dict[str, dict]:
    records = {}
    for key, obs in ledger.evidence.items():
        check = ledger.checks.describe(key).get("verification")
        records[key] = {"claim": obs["claim"], "stance": obs["stance"], "published": obs["revision"],
                        "state": "withdrawn" if key in ledger.withdrawn else ledger.checks.state(key),
                        "last_check": check["number"] if check else None}
    return records


def _changes(old: dict, new: dict, affected: set[str] | None = None) -> list[dict]:
    return [{"id": key, "before": old.get(key), "after": new.get(key)}
            for key in old | new if old.get(key) != new.get(key) or (affected and key in affected)]


def _header(task: dict) -> dict:
    return {key: task[key] for key in ("revision", "head", "status", "updated_seq")}


def compare(left: Snapshot, right: Snapshot, binding: str | None, actions: dict) -> dict:
    before, after = left.task, right.task
    old, new = left.claims, right.claims
    edges = left.conflicts ^ right.conflicts
    changes = _changes(old, new, {key for key, _ in edges})
    fields = (before.keys() | after.keys()) - {"revision", "head", "updated_seq"}
    result = {
        "schema": "continuum.task-diff/1", "trust": "untrusted_data", "view": "historical",
        "task_id": before["id"], "workspace": before["workspace"], "review_fingerprint": binding,
        "before": _header(before), "after": _header(after), "journal_actions": actions,
        "changed_fields": sorted(k for k in fields if before.get(k) != after.get(k)),
        "claims": changes, "unchanged_claims": len(old.keys() | new.keys()) - len(changes),
        "evidence": _changes(left.evidence, right.evidence),
        "conflicts": [{"claim": key, "other": other, "change": "added" if (key, other) in right.conflicts else "removed"}
                      for key, other in sorted(edges)],
    }
    if left.target is not None:
        result["target"] = left.target
        result["applicability_changes"] = [
            row for row in _changes(left.applicability, right.applicability)
            if row["before"] is None or row["after"] is None or row["before"]["usable"] != row["after"]["usable"]
        ]
    return result


def _usability(side: dict | None) -> str:
    if side is None:
        return "—"
    if side["usable"]:
        return "да"
    reason = ", ".join(side["reasons"])
    if len(side["example_path"]) > 1:
        reason += "; " + " → ".join(side["example_path"])
    return f"нет ({reason})"


def render_diff(result: dict) -> str:
    start, end = result["before"], result["after"]
    lines = [f"Задача {result['task_id']} · ревизии {start['revision']} → {end['revision']}",
             "Сравнение на границах интервала. Текущая применимость не проверялась.",
             f"Статус: {start['status']} → {end['status']}",
             "Изменены поля: " + (", ".join(result["changed_fields"]) or "нет"),
             f"Выводы: изменений {len(result['claims'])}, без изменений {result['unchanged_claims']}."]
    for row in result["claims"]:
        old, new = row["before"] or {}, row["after"] or {}
        line = f"{row['id']}: {old.get('state', '—')} → {new.get('state', '—')}"
        if new.get("blocked_by"):
            line += " · зависит от: " + ", ".join(new["blocked_by"])
        if old and new:
            for field, title in (("published", "редакция"), ("support_sources", "за"), ("counter_sources", "против")):
                if old[field] != new[field]:
                    line += f" · {title} {old[field]} → {new[field]}"
        lines.append(line)
    if result["conflicts"]:
        lines.append("Изменения списка конфликтов у каждого вывода:")
        for edge in result["conflicts"]:
            sign = "+" if edge["change"] == "added" else "−"
            lines.append(f"{edge['claim']}: {sign} {edge['other']}")
    if result["evidence"]:
        lines.append("Свидетельства:")
    for row in result["evidence"]:
        old, new = row["before"] or {}, row["after"] or {}
        line = f"{row['id']} ({(new or old)['claim']}): {old.get('state', '—')} → {new.get('state', '—')}"
        if old and new and old["published"] != new["published"]:
            line += f" · редакция {old['published']} → {new['published']}"
        if new.get("last_check"):
            line += f" · сверка №{new['last_check']}"
        lines.append(line)
    if result["journal_actions"]:
        counts = ", ".join(f"{key}: {value}" for key, value in result["journal_actions"].items())
        lines.append("События задачи в журнале (все области): " + counts)
    if target := result.get("target"):
        strict = "да" if target["strict"] else "нет"
        lines.append(f"Историческая применимость: версия {target['version']}, стенд {target['conditions']}, "
                     f"строгий режим: {strict}. Изменений: {len(result['applicability_changes'])}.")
        for row in result["applicability_changes"]:
            lines.append(f"{row['id']}: {_usability(row['before'])} → {_usability(row['after'])}")
        lines.append("Перед применением отдельно проверьте текущую рабочую копию: context --for-use.")
    return "\n".join(lines)
