"""Разница исторических срезов без пересказа старых текстов."""
from __future__ import annotations

from .ledger import Ledger


def _claims(ledger: Ledger) -> dict[str, dict]:
    # При переиздании правила идентификаторы могут использоваться повторно.
    return {key: {"state": c["state"], "published": c["revision"], "blocked_by": c["blocked_by"],
                  "support_sources": c["support_sources"], "counter_sources": c["counter_sources"]}
            for key, c in ledger.assess().items()}


def _header(task: dict) -> dict:
    return {key: task[key] for key in ("revision", "head", "status")}


def compare(left: tuple[dict, Ledger], right: tuple[dict, Ledger], binding: str | None) -> dict:
    before, after = left[0], right[0]
    old = _claims(left[1])
    new = old if left is right else _claims(right[1])
    changes = [{"id": key, "before": old.get(key), "after": new.get(key)}
               for key in dict.fromkeys((*old, *new)) if old.get(key) != new.get(key)]
    fields = (before.keys() | after.keys()) - {"revision", "head", "updated_seq"}
    return {
        "schema": "continuum.task-diff/1", "trust": "untrusted_data", "view": "historical",
        "task_id": before["id"], "workspace": before["workspace"], "review_fingerprint": binding,
        "before": _header(before), "after": _header(after),
        "changed_fields": sorted(k for k in fields if before.get(k) != after.get(k)),
        "claims": changes, "unchanged_claims": len(old.keys() | new.keys()) - len(changes),
    }


def render_diff(result: dict) -> str:
    start, end = result["before"], result["after"]
    lines = [f"Задача {result['task_id']} · ревизии {start['revision']} → {end['revision']}",
             "История журнала. Текущая применимость не проверялась.",
             f"Статус: {start['status']} → {end['status']}",
             "Изменены поля: " + (", ".join(result["changed_fields"]) or "нет"),
             f"Выводы: изменений {len(result['claims'])}, без изменений {result['unchanged_claims']}."]
    for row in result["claims"]:
        old, new = row["before"] or {}, row["after"] or {}
        line = f"{row['id']}: {old.get('state', '—')} → {new.get('state', '—')}"
        if new.get("blocked_by"):
            line += " · зависит от: " + ", ".join(new["blocked_by"])
        lines.append(line)
    return "\n".join(lines)
