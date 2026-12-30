"""Предпросмотр общих проверок. Не подтверждает изменения и не выполняет опыты."""
from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
from itertools import combinations
from math import comb

from .applicability import UNRESOLVED, evaluate, flag, project_version, version_issue
from .freshness import IDENTITY
from .ledger import canonical, identifier, require_text
from .lineage import origin_guard
from .store import _compare_checkpoint


def _digest(obj):
    return sha256(canonical(obj).encode()).hexdigest()


def snapshot(store, workspace, version, conditions, strict, *, focus=None, require_origin=False):
    """Один набор измерений, привязка и ревизии для всех выводов."""
    workspace = store._validate_workspace(workspace)
    flag(require_origin, "require_origin")
    if conditions is not None:
        conditions = require_text(conditions, "conditions", 500)
    if version is not None:
        version = require_text(version, "version", 128)
    if strict is not None and type(strict) is not bool:
        raise ValueError("strict must be boolean")
    strict = store.strict or bool(strict)
    signals = store._observe()
    specs = store.watch.sources if store.watch else []
    packets, heads = [], []
    with store._tx() as conn:
        scope = conn.binding or {"target": {"kind": "workspace"}, "origin": {}}
        origin = dict(scope["origin"])
        if project := getattr(store, "project", None):
            origin.update(project_id=project.identity, checkout_id=project.location.checkout)
        if version is None and "head" in origin:
            version = origin["head"] or "git:unresolved"
        pending, notices = store._pending(conn, workspace, signals)
        # Версия самой публикации ниже — не версия целевого проекта.
        guard = origin_guard(store, conn, version=version, conditions=conditions, strict=strict,
                             signals=signals, pending=pending, registered_only=not require_origin)
        keys = [identifier(focus)] if focus is not None else (
            row[0] for row in conn.execute(
                "SELECT DISTINCT task_id FROM events WHERE workspace=? ORDER BY task_id", (workspace,)))
        for key in keys:
            packet = store._packet(conn, workspace, key, pending)
            _compare_checkpoint(packet["task"], conn)
            store._restrict_context(conn, packet, signals)
            target = store._target_version(packet["task"], version)
            if focus is not None:
                version = target
            rows = evaluate(packet, version=target, conditions=conditions, strict=strict, signals=signals)
            heads.append((key, packet["task"]["head"]))
            heads.extend(guard(packet, rows))
            packets.append((packet, rows))
    meta = dict(workspace=workspace, origin=origin, scope=scope["target"], version=version,
                conditions=conditions, strict=strict, trust="untrusted_data")
    if require_origin:
        meta["require_origin"] = True
    if focus is not None and notices:
        meta["watch_digest"] = notices["digest"]
    meta["snapshot"] = _digest([meta, heads, specs, signals])
    return meta, packets, signals


def _identity(row):
    return {k: row[k] for k in IDENTITY if k in row}


def _obstacles(packet, rows, meta, signals, checks):
    """И по предпосылкам, ИЛИ по независимым свидетельствам одной предпосылки."""
    task = packet["task"]
    inherited = {}
    # При дрейфе одного из конкурентов ссылку на него хранит ещё активная сторона.
    opposed = {key for claim in packet["claims"] for key in claim["conflicts_with"]}
    environments, versions = {}, {}
    evidence = defaultdict(list)
    for obs in packet["evidence"]:
        if not obs.get("withdrawal") and obs.get("applicability") != "invalidated":
            evidence[obs["claim"]].append(obs)
    for claim in packet["claims"]:
        key = claim["id"]
        row = rows[key]
        groups = inherited[key] = {}
        benches = environments[key] = set()
        revisions = versions[key] = set()
        supports = [obs for obs in evidence[key] if obs["stance"] == "supports"]
        conflict = key in opposed or claim["conflicts_with"] or len(supports) != len(evidence[key])
        target_version = meta["version"] or task.get("version")
        # Дрейф артефакта не устраняет известное несовпадение версии проекта.
        # Если есть подходящая альтернатива, чужие версии не нужны для этой цели.
        version_block = None
        if target_version == UNRESOLVED:
            version_block = "version_unknown"
        elif not row["complete_basis"] and supports:
            by_issue = defaultdict(list)
            required = meta["strict"] or target_version is not None
            for obs in supports:
                issue = version_issue(project_version(task, obs), target_version, required=required)
                by_issue[issue].append(obs)
            if None in by_issue:
                supports = by_issue[None]
            else:
                version_block = "version_unknown" if "version_unknown" in by_issue else "version_different"
        watch_missing = False
        if row["complete_basis"] and not row["active"] and supports:
            # Временная недоступность объявленного источника допускает повтор,
            # но новый verify_source сам по себе не добавляет разрешение watch.
            supports = [obs for obs in supports
                        if (obs["source"], meta["conditions"] or obs.get("conditions")
                            or obs.get("verification", {}).get("conditions")) in signals]
            watch_missing = not supports
        points = set()
        for obs in supports:
            if row["active"] and obs["id"] not in row["active"]:
                continue
            env = obs.get("conditions") or obs.get("verification", {}).get("conditions")
            revision = target_version if row["complete_basis"] else project_version(task, obs)
            benches.add(env)
            revisions.add(revision)
            points.add((meta["conditions"] or env, revision))
        if row["usable"]:
            continue
        for parent in claim["requires"]:
            groups.update(inherited[parent])
            # Дополнительное подтверждение на другом стенде не мешает, если
            # всякая предлагаемая пара уже покрыта активной предпосылкой.
            if points and points <= rows[parent]["targets"]:
                continue
            benches.update(environments[parent])
            revisions.update(versions[parent])
        if conflict or claim["state"] == "contested":
            groups[key, "conflict"] = []
        if claim["withdrawal"]:
            groups[key, "withdrawn"] = []
            continue
        if (not meta["conditions"] and (None in benches or len(benches) > 1)
                or "incompatible_conditions_or_version" in row["reasons"]):
            groups[key, "review_conditions"] = []
        # Смена версии проекта сама по себе не доказывает актуальность результата
        # даже при повторной сверке одного из источников.
        if not target_version and claim["requires"] and len(revisions) > 1:
            # При дрейфе родителя evaluate видит только prerequisite.
            # Сверка файла не согласует разные версии в зависимой цепочке.
            groups[key, "review_versions"] = []
        if version_block:
            groups[key, version_block] = []
        elif not supports:
            for reason in row["reasons"]:
                if reason.startswith("version_"):
                    groups[key, reason] = []
        if watch_missing:
            groups[key, "watch_required"] = []
        elif not row["active"]:
            options = groups[key, "support"] = []
            for obs in supports:
                prior = obs.get("verification", {})
                source = obs["source"]
                bench = obs.get("conditions") or prior.get("conditions")
                target = meta["conditions"] or bench
                signal = signals.get((source, target), {})
                current = signal.get("observed", {})
                if not signal and target == prior.get("conditions"):
                    current = _identity(prior)
                check = dict(operation="repeat_test" if claim.get("test") else "verify_source",
                             source=source, previous=_identity(obs), artifact=current,
                             project_version=meta["version"] or task.get("version") or obs.get("project_version"),
                             scope=meta["scope"], conditions=target, observed_conditions=bench,
                             parameters=_digest([claim.get("test"), claim.get("scope"), signal]))
                if not bench or not check["previous"]:
                    check["unbound"] = [task["id"], obs["id"]]
                uid = _digest(check)
                existing = checks.setdefault(uid, dict(id=uid, **check, cost=None, affected=[]))
                if existing["id"] not in options:
                    options.append(uid)
        if not groups:
            groups[key, "review_conditions"] = []
    return inherited


def _independent_cases(eligible):
    """Все обязательные группы вывода и все их альтернативы остаются вместе."""
    by_check = defaultdict(list)
    for case in eligible:
        for group in case:
            for uid in group:
                by_check[uid].append(case)

    remaining = set(eligible)
    while remaining:
        pending = [remaining.pop()]
        component = {}
        while pending:
            case = pending.pop()
            if case in component:
                continue
            component[case] = eligible[case]
            for group in case:
                for uid in group:
                    pending.extend(by_check.pop(uid, ()))
        remaining.difference_update(component)
        yield component


def _representatives(component):
    # Одинаковый набор групп означает одинаковое покрытие при любых соседях.
    # Два таких ID в минимальном ответе не нужны, при ничьей берём меньший.
    effects = defaultdict(list)
    groups = {group for case in component for group in case}
    for index, group in enumerate(groups):
        for uid in group:
            effects[uid].append(index)
    representatives = {}
    for uid in sorted(effects):
        representatives.setdefault(tuple(effects[uid]), uid)
    return list(representatives.values())


def _component_plans(component, ids, budget):
    """Для каждого расхода достаточно первого оптимума, улучшающего меньший набор."""
    attainable = sum(component.values())
    covered = 0
    for size in range(1, min(len(ids), budget) + 1):
        best = None
        for selected in combinations(ids, size):
            hits = sum(weight for groups, weight in component.items()
                       if all(not group.isdisjoint(selected) for group in groups))
            if hits > covered:
                best, covered = selected, hits
                if covered == attainable:
                    break
        if best:
            yield covered, best
            if covered == attainable:
                return


def _combine_plans(components, budget, required=(), fixed_hits=0):
    """При равном расходе сравниваем (-покрытие, ID). Любую часть можно пропустить."""
    plans = {len(required): (-fixed_hits, required)}
    for options in components:
        merged = plans.copy()
        for hits, selected in options:
            for used, (score, previous) in plans.items():
                cost = used + len(selected)
                if cost > budget:
                    continue
                candidate = (score - hits, tuple(sorted(previous + selected)))
                if cost not in merged or candidate < merged[cost]:
                    merged[cost] = candidate
        plans = merged
    for score, selected in plans.values():
        yield -score, selected


def _prepare_plans(eligible, budget):
    """Проверяем суммарную стоимость всех частей до начала перебора."""
    combinations_total = group_tests = 0

    def prepare(component, available):
        nonlocal combinations_total, group_tests
        # Общая альтернатива сама по себе необязательна. Нужна группа из одного ID.
        common = frozenset.intersection(*component) if len(component) > 1 else ()
        required = tuple(sorted(uid for group in common if len(group) == 1 for uid in group))
        if required:
            count = 1
        else:
            ids = _representatives(component)
            count = sum(comb(len(ids), k) for k in range(1, min(len(ids), available) + 1))
        combinations_total += count
        group_tests += count * sum(map(len, component))
        if combinations_total > 50_000 or group_tests > 2_000_000:
            raise ValueError("too many combinations for exact planning; reduce max_checks or omit the option")
        if not required:
            return _component_plans(component, ids, available)

        remaining = available - len(required)
        if remaining < 0:
            return ()
        residual = Counter()
        for groups, weight in component.items():
            residual[frozenset(group for group in groups if group.isdisjoint(required))] += weight
        fixed_hits = residual.pop(frozenset(), 0)
        parts = [prepare(part, remaining) for part in _independent_cases(residual)] if remaining else []
        return _combine_plans(parts, available, required, fixed_hits)

    return [prepare(component, budget) for component in _independent_cases(eligible)] if budget else []


def _bundle(cases: list, budget: int) -> dict:
    """Максимальное покрытие, затем минимум проверок и лексикографически первые ID."""
    eligible = Counter(frozenset(groups) for groups in cases if all(groups))
    components = _prepare_plans(eligible, budget)
    hits, best = min(_combine_plans(components, budget), key=lambda plan: (-plan[0], len(plan[1]), plan[1]))
    return dict(max_checks=budget, check_ids=list(best), would_clear=hits, total=len(cases),
                manual=len(cases) - sum(eligible.values()), method="exact")


def recheck_plan(store, workspace, *, version=None, conditions=None, strict=None, max_checks=None):
    if max_checks is not None and (type(max_checks) is not int or not 0 <= max_checks <= 8):
        raise ValueError("max_checks must be 0..8")
    meta, packets, observed = snapshot(store, workspace, version, conditions, strict)
    signals = {(s["source"], s["conditions"]): s for s in observed}
    checks, unresolved, cases = {}, [], []
    for packet, rows in packets:
        task = packet["task"]
        if task.get("rule", {}).get("retired"):
            continue
        blockers = _obstacles(packet, rows, meta, signals, checks)
        for key in task["conclusions"] or rows:
            if not blockers[key] or (key, "withdrawn") in blockers[key]:
                continue
            ref = dict(task_id=task["id"], revision=task["revision"], claim=key)
            if "rule" in task:
                ref["rule"] = task["rule"]["key"]
            groups = [dict(claim=k, reason=r, any_of=options)
                      for (k, r), options in blockers[key].items()]
            if max_checks is not None:
                cases.append([frozenset(group["any_of"]) for group in groups])
            needed = sorted({uid for group in groups for uid in group["any_of"]})
            if not needed:
                unresolved.append(dict(**ref, remaining=groups))
            for uid in needed:
                clears = [g for g in groups if uid in g["any_of"]]
                remains = [g for g in groups if uid not in g["any_of"]]
                checks[uid]["affected"].append(dict(**ref, clears=clears, remaining=remains))
    chosen = [check for check in checks.values() if check["affected"]]
    for check in chosen:
        check.update(affected_count=len(check["affected"]),
                     last_count=sum(not r["remaining"] for r in check["affected"]))
    chosen.sort(key=lambda c: (-c["last_count"], -c["affected_count"], c["id"]))
    if max_checks is not None:
        meta["bundle"] = _bundle(cases, max_checks)
        meta["snapshot"] = _digest([meta["snapshot"], "bundle/1", meta["bundle"]])
    return dict(**meta, checks=chosen, unresolved=unresolved)
