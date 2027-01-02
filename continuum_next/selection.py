"""Узкий срез по запросу, а не второй источник истины."""
from collections import defaultdict

from .applicability import evaluate, flag, handoff_signals
from .freshness import UNUSABLE
from .ledger import references, require_complete_handoff


def _observation(entry: dict, *, with_stance: bool) -> dict:
    fields = ("id", "source", "text", "sha256", "version", "conditions", "applicability", "verification",
              "watch_issue", "project_version", "measured")
    if with_stance:
        fields += ("stance",)
    if "applicability" in entry:
        fields += ("actor", "revision")
    return {k: entry[k] for k in fields if k in entry}


def _joint_decision(ids: list[str], decisions: dict) -> dict:
    blocked = [key for key in ids if not decisions[key]["usable"]]
    if blocked:
        return dict(usable=False, reason="unusable_claims", blocking_ids=blocked, target_count=0)

    def common(keys):
        return set.intersection(*(decisions[key]["targets"] for key in keys))

    targets = common(ids)
    if targets:
        conditions, version = min(targets)
        return dict(usable=True, target=dict(conditions=conditions, version=version), target_count=len(targets))

    # Удаляем по одному лишнему ID. После удаления пересечение может
    # только расшириться, поэтому достаточно одного прохода по списку.
    conflict = ids
    for key in ids:
        others = [item for item in conflict if item != key]
        if others and not common(others):
            conflict = others
    return dict(usable=False, reason="no_common_target", blocking_ids=conflict, target_count=0)


def _joint_exclusion(key: str, decisions: dict, joint: dict) -> dict:
    decision = decisions[key]
    if not decision["usable"]:
        path = decision["example_path"]
        item = dict(id=key, reason=decision["reasons"][0], example_path=path)
        if len(path) > 1 and decisions[path[-1]]["reasons"]:
            item["cause"] = decisions[path[-1]]["reasons"][0]
        if "origin_issue" in decision:
            item["origin_issue"] = decision["origin_issue"]
        return item
    return dict(id=key, reason=joint["reason"] if key in joint["blocking_ids"] else "joint_blocked")


def select_claims(packet: dict, ids: list[str], *, strict: bool = False,
                  conditions: str | None = None, version: str | None = None,
                  origin_guard=None, for_use: bool = False, joint: bool = False) -> dict:
    """Явно показываем отклонённые варианты. Из их чисел нельзя молча делать расчёт."""
    require_complete_handoff(packet, "select")
    claims = {r["id"]: r for r in packet["claims"]}
    if not references(ids, claims):
        raise ValueError("specify at least one claim")
    task = packet["task"]
    if flag(joint, "joint"):
        if origin_guard is None:
            raise ValueError("joint selection requires a live origin check via store.select")
        ids = sorted(ids)
        for_use = True
    decisions = evaluate(packet, strict=flag(strict) or joint or packet.get("strict", False), legacy_selection=not joint,
                         conditions=conditions, version=version if version is not None else task.get("version"),
                         signals=handoff_signals(packet))
    if origin_guard is not None:
        origin_guard(packet, decisions)
    included, excluded, basis = [], [], []
    result = {"trust": "untrusted_data", "task_id": task["id"], "revision": task["revision"],
              "head": task["head"], "included": included, "excluded": excluded, "basis": basis}
    if "watch" in packet:
        result["watch"] = packet["watch"]

    # В обратном порядке DAG передаём основаниям только пары, нужные
    # выбранным выводам. При совместном применении у всех одна цель.
    needed = defaultdict(set)
    if joint:
        report = _joint_decision(ids, decisions)
        result["joint"] = report
        if not report["usable"]:
            excluded.extend(_joint_exclusion(key, decisions, report) for key in ids)
            return result
        target = report["target"]
        for key in ids:
            needed[key].add((target["conditions"], target["version"]))
    else:
        for key in ids:
            needed[key].update(decisions[key]["targets"])
    for key in reversed(claims):
        if needed.get(key):
            for parent in claims[key]["requires"]:
                needed[parent].update(needed[key])

    evidence, inactive = defaultdict(list), defaultdict(list)
    for row in packet["evidence"]:
        if row["withdrawal"] is None:
            decision = decisions[row["claim"]]
            targets = needed.get(row["claim"], decision["targets"])
            rejected = (decision["usable"] and row["stance"] == "supports"
                        and decision["candidate_targets"].get(row["id"]) not in targets)
            if joint and (rejected or row["id"] not in decision["active"]):
                continue
            table = inactive if rejected or row.get("applicability") in UNUSABLE or row.get("watch_issue") else evidence
            table[row["claim"]].append(row)

    for key in ids:
        claim = claims[key]
        fields = ("id", "state", "text", "scope", "test", "requires", "support", "applicability")
        item = {f: claim[f] for f in fields if claim.get(f)}
        if inactive[key]:
            item["inapplicable"] = [_observation(entry, with_stance=True) for entry in inactive[key]]
        if decisions[key]["usable"]:
            item["evidence"] = [_observation(entry, with_stance=False) for entry in evidence[key]]
            included.append(item)
        else:
            # Приводим один путь до причины, все непосредственные блокеры
            # и ссылку на полную ревизию, а не раздуваем срез всеми путями DAG.
            item["blocked_by"] = claim["blocked_by"]
            path = [key]
            while claims[path[-1]]["state"] in ("needs_review", "needs_revalidation"):
                parents = claims[path[-1]]["blocked_by"]
                path.append(next((p for p in parents if claims[p].get("applicability") in UNUSABLE), parents[0]))
            if claim["state"] == "supported":
                path = decisions[key]["example_path"]
                item["blocked_by"] = [p for p in claim["requires"]
                                      if not decisions[p]["usable"] or p in path[1:2]]
                item["reason"] = decisions[key]["reasons"][0]
            else:
                cause = claims[path[-1]]
                item["reason"] = "watch_unconfirmed" if cause.get("watch_blocked") else cause["state"]
            reason = claims[path[-1]]
            item["example_path"] = path
            if reason["conflicts_with"]:
                item["conflicts_with"] = reason["conflicts_with"]
            if reason["withdrawal"]:
                item["withdrawal"] = reason["withdrawal"]
            if reason.get("test"):
                item["suggested_check"] = reason["test"]
            if claim.get("applicability") and evidence[key]:
                item["evidence"] = [_observation(entry, with_stance=True) for entry in evidence[key]]
            excluded.append(item)
    # Не оставляем ссылок на невидимые предпосылки. При совместной причине
    # нескольких выводов возвращаем её один раз в порядке публикации.
    ancestors = set()
    pending = list(ids)
    while pending:
        parent = claims[pending.pop()]
        for key in parent["requires"]:
            if key not in ancestors:
                ancestors.add(key)
                pending.append(key)
    for key, claim in claims.items():
        if key not in ancestors or key in ids:
            continue
        fields = ("id", "state", "text", "scope", "requires", "conflicts_with", "withdrawal",
                  "support", "applicability", "watch_blocked")
        prerequisite = {field: claim[field] for field in fields if claim.get(field)}
        prerequisite["evidence"] = [_observation(row, with_stance=True) for row in evidence[key]]
        if inactive[key]:
            prerequisite["inapplicable"] = [_observation(row, with_stance=True) for row in inactive[key]]
        basis.append(prerequisite)
    if for_use:
        for item in included + excluded + basis:
            decision = decisions[item["id"]]
            if not decision["usable"]:
                for field in ("text", "scope", "test", "suggested_check", "withdrawal", "evidence"):
                    item.pop(field, None)
                if "origin_issue" in decision:
                    item["origin_issue"] = decision["origin_issue"]
            # Активный у предка замер может не подходить выбранному потомку.
            for group in ("evidence", "inapplicable"):
                for obs in item.get(group, ()):
                    if group == "inapplicable" or obs["id"] not in decision["active"]:
                        obs.pop("text", None)
                        obs.pop("verification", None)
    return result
