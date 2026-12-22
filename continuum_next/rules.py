"""Правило проекта — отдельная цепочка редакций в том же публичном журнале."""
from __future__ import annotations

from hashlib import sha256

from .freshness import IDENTITY, UNUSABLE
from .ledger import Ledger, identifier, require_text

KINDS = ("architecture", "business", "constraint")


def task_id(workspace: str, key: str) -> str:
    name = f"continuum.rule/1\0{workspace}\0{identifier(key)}"
    return sha256(name.encode()).hexdigest()[:32]


def definition(key: str, text: str, *, kind: str, scope: str, reason: str, source: str,
               conditions: str, version: str | None, digest: str | None) -> dict:
    if kind not in KINDS:
        raise ValueError(f"rule kind must be one of {KINDS}")
    if not version and not digest:
        raise ValueError("rule needs the primary source's version or sha256")
    rule = {"key": identifier(key), "kind": kind, "scope": require_text(scope, "scope", 500),
            "text": require_text(text, "text", 1500), "reason": require_text(reason, "reason", 1500),
            "source": require_text(source, "source", 500), "conditions": require_text(conditions, "conditions", 500)}
    if digest is not None:
        rule["sha256"] = digest
    if version is not None:
        rule["version"] = version
    Ledger._identity(rule)
    return rule


def attach_origin(rule: dict, origin: dict, evidence_id: str) -> dict:
    obs = next((o for o in origin["evidence"] if o["id"] == identifier(evidence_id)), None)
    if (not obs or obs.get("binding_conflict") or obs["withdrawal"] or obs.get("watch_issue")
            or obs["stance"] != "supports"
            or obs.get("applicability") in UNUSABLE
            or any(obs.get(k) != rule.get(k) for k in ("source", "conditions", *IDENTITY))
            or not any(c["id"] == obs["claim"] and c["state"] == "supported" for c in origin["claims"])):
        raise ValueError("origin requires an applicable supporting observation with the same identity and conditions")
    task = origin["task"]
    claims = {c["id"]: c for c in origin["claims"]}
    measured = obs.get("project_version", task.get("version"))
    if claims[obs["claim"]].get("complete_basis", task.get("complete_basis")):
        rule["complete_basis"] = True
    if not rule.get("complete_basis") and rule.get("project_version") and not measured:
        raise ValueError("origin has no project version")
    if measured and not rule.get("complete_basis"):
        if rule.get("project_version", measured) != measured:
            raise ValueError("rule and origin have different project versions")
        rule["project_version"] = measured
    rule["origin"] = {"task_id": task["id"], "revision": task["revision"], "head": task["head"],
                      "claim": obs["claim"], "evidence": evidence_id}
    parents = claims[obs["claim"]]["requires"]
    if not parents:
        return {}
    # Не превращаем зависимый результат теста в независимое правило. Сохраняем
    # снимок проверяемых оснований DAG вместе с адресами в исходной ревизии.
    pending = parents.copy()
    needed = set()
    while pending:
        name = pending.pop()
        if name not in needed:
            needed.add(name)
            pending.extend(claims[name]["requires"])
    ids, references, entries = {}, {}, []
    for name, claim in claims.items():
        if name not in needed:
            continue
        key = ids[name] = f"dep.{len(ids) + 1}"
        references[key] = name
        entries.append({"kind": "claim", "id": key, "text": claim["text"],
                        "requires": [ids[k] for k in claim["requires"]],
                        **({"complete_basis": True} if claim.get("complete_basis", task.get("complete_basis")) else {}),
                        **{k: claim[k] for k in ("scope", "test") if k in claim}})
        supports = [e for e in origin["evidence"] if e["claim"] == name and not e["withdrawal"]
                    and e["stance"] == "supports" and e.get("applicability") not in UNUSABLE and not e.get("watch_issue")
                    and not e.get("binding_conflict") and any(k in e for k in IDENTITY)]
        if not supports:
            raise ValueError("rule prerequisites need a source version or sha256")
        for i, support in enumerate(supports, 1):
            obs_id = f"{key}.{i}"
            references[obs_id] = support["id"]
            project_version = support.get("project_version", task.get("version"))
            if not project_version and rule.get("project_version") and not rule.get("complete_basis"):
                raise ValueError("origin prerequisite has no project version")
            entries.append({"kind": "evidence", "id": obs_id, "claim": key, "stance": "supports",
                            **({"project_version": project_version} if project_version else {}),
                            **{k: support[k] for k in ("text", "source", "conditions", *IDENTITY) if k in support}})
    rule["origin"]["basis"] = references
    return {"basis": entries, "requires": [ids[k] for k in parents]}


def evidence(rule: dict) -> dict:
    return {"kind": "evidence", "id": "primary", "claim": "rule", "stance": "supports", "text": rule["reason"],
            **{name: rule[name] for name in ("source", "conditions", *IDENTITY) if name in rule}}


def apply(task: dict, ledger: Ledger, event: dict) -> None:
    body, actor, rev = event["payload"], event["actor"], event["revision"]
    if task and "rule" not in task:
        raise ValueError("regular tasks cannot become project rules")
    if event["action"] == "rule_retired":
        if not task or task["rule"]["retired"]:
            raise ValueError("no active rule")
        reason = require_text(body["reason"], "reason", 500)
        for name in (*ledger.evidence, *ledger.claims):
            ledger.publish([{"kind": "withdraw", "target": name, "reason": reason}], actor, rev)
        task["rule"].update(retired=True, retirement_reason=reason)
        task.update(result=reason, conclusions=[])
        return
    rule = body["rule"]
    if event["task_id"] != task_id(event["workspace"], rule["key"]):
        raise ValueError("rule key does not match history")
    # Старые редакции остаются в цепочке, а не в поисковой проекции актуальной записи.
    ledger.reset()
    ledger.publish([*body.get("basis", []),
                    {"kind": "claim", "id": "rule", "text": rule["text"], "scope": rule["scope"],
                     "requires": body.get("requires", [])},
                    evidence(rule)], actor, rev)
    task.update(id=event["task_id"], workspace=event["workspace"], created_at=task.get("created_at", event["at"]),
                title=f"{rule['key']} · {rule['scope']}"[:250], objective=rule["text"], result=rule["reason"],
                status="done", next_step="", lease_owner=None, lease_until=None, conclusions=["rule"],
                rule={**rule, "retired": False})
    for src, dst in (("project_version", "version"), ("complete_basis", "complete_basis")):
        if src in rule:
            task[dst] = rule[src]
        else:
            task.pop(dst, None)
    if "origin" in rule:
        task["related"] = [rule["origin"]["task_id"]]
    else:
        task.pop("related", None)


def describe(packet: dict, decision: dict | None = None) -> dict:
    task = packet["task"]
    claim = next(c for c in packet["claims"] if c["id"] == "rule")
    current = not task["rule"]["retired"] and claim["state"] == "supported" and not claim.get("watch_blocked")
    return {**task["rule"], "id": task["id"], "revision": task["revision"], "head": task["head"],
            "seq": task["updated_seq"], "state": claim["state"], "current": current,
            **({"usable": decision["usable"], "reasons": decision["reasons"],
                **({"example_path": decision["example_path"]} if not decision["usable"] else {})}
               if decision else {}),
            **({"watch_blocked": True} if claim.get("watch_blocked") else {})}
