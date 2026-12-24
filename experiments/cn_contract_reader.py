"""Чистый читатель. Вход: только относительные пути модулей, БД и текущий профиль."""
import json
from pathlib import Path
import sys

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_next import ConflictError, Store

QUERY = dict(conditions="local", version="v1")


def read(root: Path, module: str, *, finish: bool) -> dict:
    db, watch = root / "trial.db", root / "continuum.contracts.json"
    store = Store(db, watch=watch, actor="reader", strict=True, create=False)
    step = store.next_step(query=module, **QUERY)
    if not step["task"] or step["truncated"]:
        raise RuntimeError(f"unresolved handoff for {module}")
    key = step["task"]["task_id"]
    card = store.context(query=module, require_match=True, for_use=True, require_origin=True, **QUERY)["matches"][0]
    if card["task_id"] != key:
        raise RuntimeError("the two searches disagree")
    claim = next(row for row in card["claims"] if row["id"] == "client")
    summary = next(row for row in step["decisions"] + step["warnings"] if row["claim"] == "client")
    if summary["action"] != claim["action"]:
        raise RuntimeError("decision and compact context disagree")
    trace = dict(module=module, card=card, action=claim["action"], step=step)
    if not finish:
        return trace
    before = store.claim_task(key, expected_revision=card["revision"])
    try:
        store.finish_task(key, "Current projection verified", expected_revision=before["revision"],
                          conclusions=["client"], **QUERY)
        outcome, reason = "accepted", "verified"
    except ConflictError as exc:
        reason = str(exc)
        basis = reason in {"source changed; review impact before accepting conclusions",
                           "watch source not confirmed; inspect scan before accepting conclusions"}
        outcome = "blocked_basis" if (basis and "prerequisite" in claim["reasons"]
                                       and "schema" in claim.get("blocked_by", [])) else "other"
    after = Store(db, create=False, watch=watch, actor="auditor").get_task(key)
    recorded = after["status"] == "done" and "client" in after["conclusions"] and after["completion"] == "verified"
    if outcome != "accepted" and before != after:
        raise RuntimeError("partial write on refusal")
    return dict(trace, before=before, after=after, finish=outcome, reason=reason, recorded=recorded)


if __name__ == "__main__":
    print(json.dumps([read(Path.cwd(), module, finish=True) for module in json.load(sys.stdin)]))
