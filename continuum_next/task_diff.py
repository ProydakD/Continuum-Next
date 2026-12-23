"""Разница исторических срезов без пересказа старых текстов."""
from __future__ import annotations

from typing import NamedTuple

from .ledger import Ledger


class Snapshot(NamedTuple):
    task: dict
    claims: dict
    evidence: dict
    conflicts: set[tuple[str, str]]


def snapshot(task: dict, ledger: Ledger) -> Snapshot:
    # При переиздании правила идентификаторы могут использоваться повторно.
    states = ledger.assess()
    claims = {key: {"state": c["state"], "published": c["revision"], "blocked_by": c["blocked_by"],
                    "support_sources": c["support_sources"], "counter_sources": c["counter_sources"]}
              for key, c in states.items()}
    # При устаревшем основании связь может быть односторонней.
    conflicts = {(key, other) for key, c in states.items() for other in c["conflicts_with"]}
    return Snapshot(task.copy(), claims, _evidence(ledger), conflicts)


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
    return {
        "schema": "continuum.task-diff/1", "trust": "untrusted_data", "view": "historical",
        "task_id": before["id"], "workspace": before["workspace"], "review_fingerprint": binding,
        "before": _header(before), "after": _header(after), "journal_actions": actions,
        "changed_fields": sorted(k for k in fields if before.get(k) != after.get(k)),
        "claims": changes, "unchanged_claims": len(old.keys() | new.keys()) - len(changes),
        "evidence": _changes(left.evidence, right.evidence),
        "conflicts": [{"claim": key, "other": other, "change": "added" if (key, other) in right.conflicts else "removed"}
                      for key, other in sorted(edges)],
    }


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
    return "\n".join(lines)
