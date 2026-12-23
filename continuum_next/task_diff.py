"""Разница исторических срезов без пересказа старых текстов."""
from __future__ import annotations

from typing import NamedTuple

from .ledger import Ledger


class Snapshot(NamedTuple):
    task: dict
    claims: dict
    evidence: dict


def snapshot(task: dict, ledger: Ledger) -> Snapshot:
    return Snapshot(task.copy(), _claims(ledger), _evidence(ledger))


def _claims(ledger: Ledger) -> dict[str, dict]:
    # При переиздании правила идентификаторы могут использоваться повторно.
    return {key: {"state": c["state"], "published": c["revision"], "blocked_by": c["blocked_by"],
                  "support_sources": c["support_sources"], "counter_sources": c["counter_sources"]}
            for key, c in ledger.assess().items()}


def _evidence(ledger: Ledger) -> dict[str, dict]:
    records = {}
    for key, obs in ledger.evidence.items():
        check = ledger.checks.describe(key).get("verification")
        records[key] = {"claim": obs["claim"], "stance": obs["stance"], "published": obs["revision"],
                        "state": "withdrawn" if key in ledger.withdrawn else ledger.checks.state(key),
                        "last_check": check["number"] if check else None}
    return records


def _changes(old: dict, new: dict) -> list[dict]:
    return [{"id": key, "before": old.get(key), "after": new.get(key)}
            for key in old | new if old.get(key) != new.get(key)]


def _header(task: dict) -> dict:
    return {key: task[key] for key in ("revision", "head", "status", "updated_seq")}


def compare(left: Snapshot, right: Snapshot, binding: str | None, actions: dict) -> dict:
    before, after = left.task, right.task
    old, new = left.claims, right.claims
    changes = _changes(old, new)
    fields = (before.keys() | after.keys()) - {"revision", "head", "updated_seq"}
    return {
        "schema": "continuum.task-diff/1", "trust": "untrusted_data", "view": "historical",
        "task_id": before["id"], "workspace": before["workspace"], "review_fingerprint": binding,
        "before": _header(before), "after": _header(after), "journal_actions": actions,
        "changed_fields": sorted(k for k in fields if before.get(k) != after.get(k)),
        "claims": changes, "unchanged_claims": len(old.keys() | new.keys()) - len(changes),
        "evidence": _changes(left.evidence, right.evidence),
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
        if old.get("state") == new.get("state"):
            line += (f" · редакция {old['published']} → {new['published']}"
                     f" · за {old['support_sources']} → {new['support_sources']}"
                     f" · против {old['counter_sources']} → {new['counter_sources']}")
        lines.append(line)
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
