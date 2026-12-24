"""Один подтверждаемый пересмотр на пространство. Связи related здесь не участвуют."""
from __future__ import annotations

import sqlite3
from collections import defaultdict, deque
from hashlib import sha256

from . import review_scope
from .freshness import IDENTITY, UNUSABLE
from .ledger import DIGEST, Ledger, canonical, require_text


def change(source: str, *, conditions: str, reason: str, version: str | None = None,
           sha256: str | None = None, previous_version: str | None = None,
           previous_sha256: str | None = None) -> dict:
    item = {"source": require_text(source, "source", 500),
            "conditions": require_text(conditions, "conditions", 500),
            "reason": require_text(reason, "reason", 500)}
    for field, value, old in (("version", version, previous_version), ("sha256", sha256, previous_sha256)):
        if old is not None and value is None:
            raise ValueError(f"previous_{field} requires observed {field}")
        for key, raw in ((field, value), ("previous_" + field, old)):
            if raw is not None:
                item[key] = require_text(raw, key, 128)
                if field == "sha256" and not DIGEST.fullmatch(item[key]):
                    raise ValueError("invalid SHA-256")
    if not any(k in item for k in IDENTITY):
        raise ValueError("supply the observed sha256 and/or version")
    return item


def differences(obs: dict, item: dict) -> list[str]:
    if obs["source"] != item["source"] or obs.get("conditions", item["conditions"]) != item["conditions"]:
        return []
    if any("previous_" + k in item and obs.get(k) != item["previous_" + k] for k in IDENTITY):
        return []
    return [k for k in IDENTITY if k in obs and k in item and obs[k] != item[k]]


def _include_copies(ledger: Ledger, selected: dict[str, dict]) -> None:
    """Без версии метка сама по себе недостаточна. Нужен замер того же источника в этой задаче."""
    bindings = defaultdict(set)
    sources = {}
    for key, item in selected.items():
        pair = item["source"], item["conditions"]
        sources[pair] = item
        original = ledger.evidence[key]
        if all(k in original for k in IDENTITY):
            bindings[pair].update((k, original[k]) for k in IDENTITY)
    for pair, item in sources.items():
        for key, obs in ledger.evidence.items():
            present = [(k, obs[k]) for k in IDENTITY if k in obs]
            if (not present or (len(present) == 1 and present[0] in bindings[pair])) and (
                    _unbound(obs, item) and key not in ledger.withdrawn and obs["claim"] not in ledger.withdrawn
                    and ledger.checks.state(key) not in UNUSABLE):
                selected.setdefault(key, item)


def targets(ledger: Ledger, changes: list[dict]) -> dict[str, int]:
    """Не переаттестуем совпавшие/независимые замеры и не оживляем отозванные."""
    result = {}
    for key, obs in ledger.evidence.items():
        if (key in ledger.withdrawn or obs["claim"] in ledger.withdrawn
                or ledger.checks.state(key) in UNUSABLE):
            continue
        for index, item in enumerate(changes):
            if differences(obs, item):
                result[key] = index
                break
    if result:
        selected = {k: changes[i] for k, i in result.items()}
        _include_copies(ledger, selected)
        result.update({k: changes.index(v) for k, v in selected.items() if k not in result})
    return result


def _unbound(obs: dict, item: dict) -> bool:
    return (not all(k in obs for k in IDENTITY) and obs["source"] == item["source"]
            and obs.get("conditions", item["conditions"]) == item["conditions"])


def mark(ledger: Ledger, checks: dict[str, dict], actor: str, revision: int, *, pending: bool = False) -> None:
    # В каноническом JSON ключи словаря сортируются. Нумерация сверок в транзакции
    # и при последующем проигрывании событий должна совпадать.
    for key, item in sorted(checks.items()):
        obs = ledger.evidence[key]
        bound = bool(differences(obs, item))
        if key in ledger.withdrawn or not (bound or _unbound(obs, item)):
            raise ValueError("source review must refer to a mismatched active observation")
        check = {**item, "actor": actor, "revision": revision, "target": key, "scope": "workspace"}
        if not bound:
            check["unbound"] = True
        if pending:
            check["pending"] = True
        ledger.checks.mark_changed(check, obs)


def mark_inherited(ledger: Ledger, prior: dict, actor: str, revision: int) -> None:
    checks = {k: {**item, "inherited": True} for k, item in prior.items() if k not in ledger.withdrawn
              and ledger.checks.state(k) != "invalidated"}
    _include_copies(ledger, checks)
    mark(ledger, checks, actor, revision)


def preview_task(task: dict, ledger: Ledger, checks: dict[str, dict]) -> dict:
    """Все непосредственные основания и один кратчайший путь для каждого зависимого решения."""
    before = ledger.assess()
    mark(ledger, checks, "watch", task["revision"], pending=True)
    after = ledger.assess()
    paths, observations = {}, []
    for key, item in checks.items():
        obs = ledger.evidence[key]
        paths.setdefault(obs["claim"], [obs["claim"], key, obs["source"]])
        observations.append({**{k: obs[k] for k in ("claim", "id", "source", "stance", "conditions", *IDENTITY)
                                if k in obs}, "changed": differences(obs, item)})
    dependents = defaultdict(list)
    for key, claim in after.items():
        for parent in claim["requires"]:
            dependents[parent].append(key)
        for other in claim["alternatives"]:
            if before[key]["state"] != claim["state"] or before[other]["state"] != after[other]["state"]:
                dependents[other].append(key)
                dependents[key].append(other)
    queue = deque(paths)
    while queue:
        key = queue.popleft()
        for child in dependents[key]:
            if child not in paths and not after[child]["withdrawal"]:
                paths[child] = [child, *paths[key]]
                queue.append(child)
    claims = [{"id": key, "before": before[key]["state"], "after": after[key]["state"],
               "accepted": key in task["conclusions"], "path": path}
              for key, path in paths.items() if not after[key]["withdrawal"]]
    return {"task_id": task["id"], "title": task["title"], "status": task["status"],
            "revision": task["revision"], "head": task["head"], "observations": observations, "claims": claims}


SCOPED = """instr(payload, '"review_scope":')>0 OR instr(payload, '"scoped_prior":')>0"""


def scoped_tasks(conn, workspace):
    # Общий индекс хранит термы, но статус снимка мог быть рассчитан в другой копии.
    return {r[0] for r in conn.execute(
        f"SELECT DISTINCT task_id FROM events WHERE workspace=? AND ({SCOPED})", (workspace,))}


def _reviews(store, conn: sqlite3.Connection, workspace: str, *, all_scopes: bool = False,
             before_seq: int | None = None):
    rows = conn.execute("SELECT * FROM events WHERE workspace=? AND action='source_reviewed' "
                        "AND request_key IS NOT NULL AND (? IS NULL OR seq<?) ORDER BY seq DESC",
                        (workspace, before_seq, before_seq))
    for row in rows:
        body = store._decode(row)["payload"]
        scope = body.get("review_scope", {"kind": "project"})
        if all_scopes or (review_scope.same_target(scope, (conn.binding or {}).get("target", {"kind": "project"}))
                          if conn.planning else review_scope.applies(conn, scope)):
            yield body


def _replacements(store, conn: sqlite3.Connection, workspace: str, changes: list[dict], returns: dict) -> dict:
    # При A → B → C → A заменяется C, а не значение B из первой квитанции.
    # Явное ограничение по предыдущей версии приоритетнее истории наблюдений.
    fields = {i: differences(changes[i], previous) for i, previous in returns.items()}
    needed = {(changes[i]["source"], changes[i]["conditions"], name)
              for i, names in fields.items() for name in names if "previous_" + name not in changes[i]}
    latest = {}
    if needed:
        # _reviews идёт с конца. После первого совпадения более старые значения уже не влияют.
        for body in _reviews(store, conn, workspace):
            for item in body["changes"]:
                for name in IDENTITY:
                    key = item["source"], item["conditions"], name
                    if name in item and key in needed:
                        latest[key] = item[name]
                        needed.remove(key)
            if not needed:
                break
    result = {}
    for i, previous in returns.items():
        observed = changes[i]
        result[i] = {}
        for field in fields[i]:
            key = observed["source"], observed["conditions"], field
            replaced = observed.get("previous_" + field, latest.get(key, previous[field]))
            if replaced != observed[field]:
                result[i][field] = replaced
    return result


def measurements(store, signals) -> str:
    return sha256(canonical([store.watch.sources, signals]).encode()).hexdigest()


def plan(store, conn: sqlite3.Connection, workspace: str, changes: list[dict], *, full_scan: bool = False,
         observed: str | None = None) -> dict:
    from .search_index import review_candidates, source_candidates

    conn.planning = True
    ids = review_candidates(conn, workspace, changes, full_scan=full_scan)
    if changes:
        ids.update(scoped_tasks(conn, workspace))
    rows = []
    for key in sorted(ids):
        task, ledger = store._read(conn, key, workspace)
        if task.get("rule", {}).get("retired"):
            continue
        matches = targets(ledger, changes)
        if matches:
            row = preview_task(task, ledger, {k: changes[i] for k, i in matches.items()})
            for obs in row["observations"]:
                obs["change"] = matches[obs["id"]]
            rows.append(row)
    body = {"workspace": workspace, "changes": changes, "tasks": rows}
    # Возможен A → B → A без единого опубликованного замера B. Новая сверка
    # разрешает будущие A, но ничего не меняет в применимости старых наблюдений.
    probes = [{"kind": "evidence", "id": i, **item} for i, item in enumerate(changes)
              if not item.get("target_only")]
    returns = inherited(store, conn, workspace, probes)
    if returns:
        body["restorations"] = []
        holders = defaultdict(set)
        replacements = _replacements(store, conn, workspace, changes, returns)
        for i, item in returns.items():
            restored = changes[i]
            replaced = replacements[i]
            body["restorations"].append({"change": i, "prior_review": item["review_id"], "replaces": replaced})
            for field in differences(restored, item):
                for key in source_candidates(conn, workspace, restored["source"], field, restored[field],
                                             full_scan=full_scan):
                    holders[key].add((i, field))
        receipts = []
        # Ранее сверявшие задачу с B участники должны иметь возможность
        # опубликовать новый A. В историю добавляем факт возврата, не подтверждение A.
        for key in sorted(holders.keys() - {row["task_id"] for row in rows}):
            task, ledger = store._read(conn, key, workspace)
            if task.get("rule", {}).get("retired"):
                continue
            if any(ledger.checks.blocker(changes[i]) and any(
                    obs["source"] == changes[i]["source"] and obs.get(field) == changes[i][field]
                    for obs in ledger.evidence.values()) for i, field in holders[key]):
                receipts.append({"task_id": key, "revision": task["revision"], "head": task["head"]})
        if not rows and not receipts:
            previous = next(iter(returns.values()))
            key = conn.execute("SELECT task_id FROM events WHERE workspace=? AND request_key=?",
                               (workspace, "impact:" + previous["review_id"])).fetchone()[0]
            task, _ = store._read(conn, key, workspace)
            receipts.append({"task_id": key, "revision": task["revision"], "head": task["head"]})
        if receipts:
            body["receipt_tasks"] = receipts
    conn.planning = False
    if observed:
        body["measurements"] = observed
    if conn.binding:
        body["binding"] = conn.binding
    return {**body, "schema": "continuum.impact/1", "trust": "untrusted_data", "status": "preview",
            "affected_tasks": len(rows), "digest": sha256(canonical(body).encode()).hexdigest()}


def _retired(report: dict) -> list[dict]:
    """Запоминаем только действительно встреченные старые идентичности, не все будущие версии."""
    old = defaultdict(set)
    for row in report["tasks"]:
        for obs in row["observations"]:
            for field in obs["changed"]:
                old[obs["change"], field].add(obs[field])
    for restoration in report.get("restorations", []):
        for field, value in restoration["replaces"].items():
            old[restoration["change"], field].add(value)
    return [{"index": i, "field": name, "values": sorted(values)} for (i, name), values in sorted(old.items())]


def inherited(store, conn: sqlite3.Connection, workspace: str, entries: list, *, history=None) -> dict:
    """Новая копия известной старой версии не становится свежей от переноса в другую задачу."""
    observations = []
    for entry in entries:
        if (isinstance(entry, dict) and entry.get("kind") == "evidence"
                and isinstance(entry.get("id"), (str, int)) and any(k in entry for k in IDENTITY)):
            normalized = {**entry, "source": require_text(entry.get("source"), "source", 500)}
            Ledger._identity(normalized)
            observations.append(normalized)
    if not observations:
        return {}
    result = {}
    restored = set()
    for body in (_reviews(store, conn, workspace) if history is None else history):
        scope_key = canonical(body.get("review_scope", {"kind": "project"}))
        for retired in body["retired"]:
            item = body["changes"][retired["index"]]
            for obs in observations:
                field = retired["field"]
                if (scope_key, obs["id"], field) in restored or obs.get(field) not in retired["values"]:
                    continue
                if field in differences(obs, item):
                    result.setdefault(obs["id"], {**item, "review_id": body["review_id"]})
        # Возврат одной версии не переаттестует старые байты и наоборот.
        for index in body.get("restored", []):
            item = body["changes"][index]
            for obs in observations:
                if obs["source"] == item["source"] and obs.get("conditions", item["conditions"]) == item["conditions"]:
                    restored.update((scope_key, obs["id"], k) for k in IDENTITY if k in item and obs.get(k) == item[k])
        observations = [obs for obs in observations if obs["id"] not in result]
        if not observations:
            break
    return result


def publication_history(store, conn, workspace: str, ledger: Ledger, entries: list) -> dict:
    """Снимок долгов в каждой области: поздняя публикация из чистой копии не обходит отзыв."""
    if not any(isinstance(row, dict) and row.get("kind") == "evidence" for row in entries):
        publication_checks(store, conn, workspace, ledger, entries)
        return {}
    histories = defaultdict(list)
    for event in _reviews(store, conn, workspace, all_scopes=True):
        target = event.get("review_scope", {"kind": "project"})
        histories[canonical(target)].append(event)
    result, scoped = {}, []
    for history in histories.values():
        scope = history[0].get("review_scope", {"kind": "project"})
        prior = publication_checks(store, conn, workspace, ledger, entries, history=history,
                                   validate=review_scope.applies(conn, scope))
        if prior:
            if scope["kind"] == "project":
                result["prior"] = prior
            else:
                scoped.append({"scope": scope, "prior": prior})
    if scoped:
        result["scoped_prior"] = scoped
    return result


def _confirms(check: dict, obs: dict) -> bool:
    return all(str(check.get(k, "")).strip() == str(obs.get(k, "")).strip() for k in IDENTITY)


def projected_checks(store, conn, ledger: Ledger, event: dict, entries: list) -> list:
    """Сверка могла пройти в другой копии, где эту идентичность не отзывали."""
    matches = {}
    for i, row in enumerate(entries):
        if isinstance(row, dict) and row.get("kind") == "verification" and row.get("verdict") == "checked":
            key = row["target"]
            if (key in ledger.evidence and ledger.checks.state(key) == "stale"
                    and _confirms(row, ledger.evidence[key])):
                matches[i] = key
    if not matches:
        return entries
    # Важен префикс журнала ДО сверки. Позднейший возврат разрешает новый
    # замер, но не делает ранее отвергнутую сверку действительной задним числом.
    workspace = event["workspace"]
    history = _reviews(store, conn, workspace, before_seq=event["seq"])
    observations = [ledger.evidence[key] for key in set(matches.values())]
    blocked = inherited(store, conn, workspace, observations, history=history)
    return [row for i, row in enumerate(entries) if matches.get(i) not in blocked]


def publication_checks(store, conn: sqlite3.Connection, workspace: str, ledger: Ledger, entries: list,
                       *, history=None, validate: bool = True) -> dict:
    """Сверка старой копии не отменяет подтверждённое изменение в пространстве."""
    from .store import ConflictError

    observations = []
    checked = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("kind") == "evidence":
            observations.append(entry)
        elif (entry.get("kind") == "verification" and entry.get("verdict") == "checked"
              and isinstance(entry.get("target"), str)):
            checked.setdefault(entry["target"], []).append(entry)
    if not checked:
        return inherited(store, conn, workspace, observations, history=history)
    observations.extend(ledger.evidence[key] for key in checked if key in ledger.evidence)
    prior = inherited(store, conn, workspace, observations, history=history)
    for obs in observations:
        key = obs.get("id")
        if not validate or not isinstance(key, str) or key not in prior:
            continue
        for check in checked.get(key, []):
            if _confirms(check, obs):
                raise ConflictError("source version superseded; confirm a return with impact or scan first")
    return {key: item for key, item in prior.items() if key not in ledger.evidence}


def review(store, workspace: str, changes: list[dict], confirm: str | None, *, signals=None) -> dict:
    from .store import ConflictError

    if confirm is not None and (not isinstance(confirm, str) or not DIGEST.fullmatch(confirm)):
        raise ValueError("confirmation requires the preview digest")
    with store._tx(write=confirm is not None) as conn:
        observed = measurements(store, signals) if signals is not None else None
        if observed and confirm is not None and observed != measurements(store, store._observe()):
            raise ConflictError("watch measurements changed; preview again")
        if conn.binding and conn.binding["origin"].get("head", True) is None:
            raise ValueError("unresolved Git HEAD; cannot bind a review")
        if confirm is not None:
            if conn.binding and conn.execute("PRAGMA user_version").fetchone()[0] < 3:
                raise ConflictError("scoped reviews require upgrade on a copy")
            request_key = "impact:" + confirm
            first = conn.execute("SELECT * FROM events WHERE workspace=? AND request_key=?",
                                 (workspace, request_key)).fetchone()
            if first:
                event = store._decode(first)
                if event["action"] != "source_reviewed" or event["payload"]["changes"] != changes or (
                        event["payload"].get("binding") != conn.binding
                        or event["payload"].get("measurements") != observed):
                    raise ConflictError("confirmation does not match the observed changes")
                return {"schema": "continuum.impact/1", "workspace": workspace, "trust": "untrusted_data",
                        "status": "repeated", "digest": confirm, "affected_tasks": event["payload"]["count"],
                        "changes": changes, "tasks": []}
        report = plan(store, conn, workspace, changes, observed=observed)
        if confirm is None:
            return report
        if report["digest"] != confirm:
            raise ConflictError("source or task revisions changed; preview again")
        anchors = report["tasks"] + report.get("receipt_tasks", [])
        returned = [r["change"] for r in report.get("restorations", [])]
        protected = False
        for i, row in enumerate(anchors):
            task, ledger = store._read(conn, row["task_id"], workspace)
            policy = task.get("delivery", {})
            if policy.get("watch"):
                if observed is None:
                    raise ConflictError("registered watch requires a scan preview and confirmation")
                store._check_delivery_profile(policy)
                protected = True
            # Не дублируем одно и то же измерение и длинную причину для каждой
            # строки контракта. Любая цепочка должна восстанавливаться отдельно.
            refs = {obs["id"]: obs["change"] for obs in row.get("observations", [])}
            selected = sorted(set(refs.values())) if i else range(len(changes))
            offsets = {index: n for n, index in enumerate(selected)}
            body = {"checks": {key: offsets[j] for key, j in refs.items()}, "review_id": confirm,
                    "changes": [changes[j] for j in selected]}
            if conn.binding:
                body.update(review_scope=conn.binding["target"], binding=conn.binding)
            if returned:
                body["returns"] = [changes[j] for j in returned]
            if not i:
                if observed:
                    body["measurements"] = observed
                body.update(count=report["affected_tasks"], retired=_retired(report), restored=returned)
            saved = store._append(conn, task, ledger, workspace, "source_reviewed", body,
                                  None if i else request_key)
            row["new_revision"] = saved["revision"]
        if protected:
            store.watch.check_profile()
            if observed != measurements(store, store._observe()):
                raise ConflictError("watch changed during confirmation; preview again")
        report["status"] = "applied" if anchors else "unchanged"
        return report
