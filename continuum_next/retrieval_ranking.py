"""Выбор адресного основания в живой проекции перед ограничением поисковой выдачи."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .applicability import evaluate, measured_sources, observation_target, project_version
from .freshness import UNUSABLE
from .search import Query, _keys, single_name


# Соседние написания остаются в поиске, но не могут вытеснить названный адрес.
_ADDRESS = {
    "task_id": 8, "source": 7, "symbol_source": 6, "source_separators": 6,
    "claim_id": 5, "evidence_id": 5, "replacement": 5, "symbol": 4, "symbol_variant": 3,
    "case_variant": 2, "explicit_name": 1, "title": 0, "terms": 0, "vector": 0,
    "linked_context": 0, "different_source": -1, "different_symbol": -1,
}
_VERSION_ONLY = 2


@dataclass
class Assessment:
    rank: tuple
    decisions: dict
    explanation: dict
    targets: list[str]


def _observations(kind, observations):
    keys = list(dict.fromkeys(obs["claim"] for obs in observations))
    return kind, keys, observations


def _address(packet, terms: Query, claim_hits, similarity, relation):
    """Какой тезис или конкретное измерение отвечает на вопрос в этой задаче."""
    query = terms.query
    task = packet["task"]
    evidence = packet["evidence"]
    if query == task["id"] or not query:
        return "task_id" if relation == "focus" or query else "terms", list(claim_hits), []
    if terms.qualified:
        return _observations(*terms.qualified_evidence(packet))
    if terms.paths:
        level, observations = terms.path_evidence(packet)
        if observations:
            return _observations(("case_variant", "source_separators", "source")[level], observations)
        if relation == "linked" and terms.focus_has_path:
            return "linked_context", list(claim_hits), []
        return "different_source", [], []
    direct = [obs for obs in evidence if obs["source"] == query]
    if direct:
        return _observations("source", direct)
    if query in claim_hits:
        return "claim_id", [query], []
    for obs in evidence:
        if obs["id"] == query:
            return "evidence_id", [obs["claim"]], [obs]
    if single_name(query):
        kind, observations = terms.named_evidence(packet)
        if kind != "different_symbol":
            return _observations(kind, observations)

    # Оцениваем упоминания внутри задачи. Совпадение в заголовке относится
    # ко всей задаче лишь тогда, когда нет более конкретного тезиса.
    scores = {key: terms.score(hits) for key, hits in claim_hits.items()}
    strongest = max(scores.values(), default=None)
    keys = [key for key, score in scores.items() if score == strongest]
    kind = "title" if task["title"] == query else "terms"
    if similarity is not None and not terms.score(_keys(task["title"], task["objective"]))[2]:
        kind = "vector"
    if not strongest or not strongest[2]:
        return kind, keys, []
    # Два измерения одного тезиса могут относиться к разным фрагментам.
    # Ограничиваем только те тезисы, для которых сам замер уточняет запрос.
    by_claim = defaultdict(list)
    for obs in evidence:
        if obs["claim"] in keys:
            score = terms.score(_keys(obs["id"], obs["source"], obs["text"]))
            if score[2]:
                by_claim[obs["claim"]].append((score, obs))
    observations = []
    for candidates in by_claim.values():
        best = max(score for score, _ in candidates)
        observations.extend(obs for score, obs in candidates if score == best)
    return kind, keys, observations


def _restrict_to_targets(packet, decisions, keys):
    """Допустимы только адресные тезисы и их обязательные предпосылки."""
    required = set(keys)
    for claim in reversed(packet["claims"]):
        key = claim["id"]
        if key in required:
            required.update(claim["requires"])
            continue
        row = decisions[key]
        row.update(usable=False, reasons=row["reasons"] or ["no_matching_observation"])
        row["active"].clear()
        row["targets"].clear()


def _outcome(task, claim, row, evidence, measured, version, conditions, strict):
    """Точное опровержение важнее независимой поддержки независимо от времени."""
    reason = row.get("origin_issue", {}).get("reason") or next(iter(row["reasons"]), "supported")
    if claim["withdrawal"]:
        return 0, "superseded" if "superseded_by" in task else "withdrawn", None
    if row["usable"]:
        return 5, "supported", next((obs["id"] for obs in evidence if obs["id"] in row["active"]), None)
    live = [obs for obs in evidence if not obs["withdrawal"]]
    same_version = False
    lost_support = False
    matched = None
    for obs in live or evidence:
        pair, _ = observation_target(task, claim, obs, measured, version=version,
                                     conditions=conditions, strict=strict)
        same_version |= version is not None and project_version(task, obs) == version
        if pair is None:
            continue
        # Спорным тезис мог сделать другой замер, в том числе для другой версии.
        status = obs.get("applicability")
        if (claim["state"] == "contested" and not obs["withdrawal"] and status not in UNUSABLE
                and (obs["stance"] == "contradicts" or claim["conflicts_with"])):
            return 6, "contested", obs["id"]
        if obs["stance"] == "supports" and (obs["withdrawal"] or status == "stale"):
            lost_support = True
        matched = obs["id"]
    if matched is not None:
        # Потеря поддержки сохраняет приоритет предупреждения. Утративший
        # силу контрпример сам по себе не вытесняет независимую поддержку.
        if not live:
            return (5 if lost_support else 4), "observation_withdrawn", matched
        if reason in ("watch_unconfirmed", "invalidated") or (
                reason == "stale" and (lost_support or claim["conflicts_with"] or row.get("origin_issue"))):
            return 5, reason, matched
        return 4, reason, matched
    if reason in ("basis_unconfirmed", "required_observation_unconfirmed", "watch_unconfirmed"):
        return 3, reason, None
    return (_VERSION_ONLY if same_version else 1), reason, next((obs["id"] for obs in evidence), None)


def address_hint_rank(terms, hits, title, same, seq, similarity, superseded, *, alternate=None):
    """Ранг подсказки без буквального адреса одинаков для индекса и журнала."""
    # У совпадения только по частям адреса есть максимум версия задачи.
    # У другого разделителя может быть и проверенный замер в нужной среде.
    level = _VERSION_ONLY if same else 0
    if alternate is not None:
        level = alternate
    quality = alternate is not None, terms.relevance(terms.score(hits), similarity), terms.score(title)
    return 1, _ADDRESS["different_source"], level, quality, not superseded, seq


def assess(packet, terms, relation, claim_hits, hits, title, similarity, version, conditions, origin_guard):
    task = packet["task"]
    # Без общей цели оцениваем каждую задачу как при живом select.
    # Для подсказок без адреса, как и в индексе, важен только общий фильтр.
    target = version if version is not None else task.get("version")
    strict = packet.get("_strict", False)
    signals = packet.get("_signals", ())
    kind, keys, observations = _address(packet, terms, claim_hits, similarity, relation)
    addressed = defaultdict(set)
    for obs in observations:
        addressed[obs["claim"]].add(obs["id"])
    decisions = evaluate(packet, version=target, conditions=conditions, strict=strict, signals=signals,
                         addressed=addressed)
    if origin_guard is not None:
        origin_guard(packet, decisions)
    symbol = kind in ("symbol", "symbol_variant", "case_variant") and not terms.paths
    if terms.qualified or kind == "different_source" or symbol:
        allowed = [] if kind == "case_variant" and terms.case_sensitive else keys
        _restrict_to_targets(packet, decisions, allowed)

    # Опровержение того же тезиса на том же источнике может не повторять
    # имя метода. Учитываем его при выборе предупреждения, не расширяя
    # набор подтверждений для evaluate. Явное имя другого метода исключаем.
    sources = {(obs["claim"], obs["source"]) for obs in observations}
    evidence = defaultdict(list)
    for obs in packet["evidence"]:
        key = obs["claim"]
        if key in addressed and obs["id"] not in addressed[key]:
            if obs["stance"] != "contradicts" or (key, obs["source"]) not in sources:
                continue
            if terms.names_another_method(obs):
                continue
        evidence[key].append(obs)
    measured = measured_sources(signals)
    claims = {row["id"]: row for row in packet["claims"]}
    outcomes = {key: _outcome(task, claims[key], decisions[key], evidence[key], measured, target,
                              conditions, strict or "delivery" in task) for key in keys}
    winner = max(outcomes, key=lambda key: outcomes[key][0], default=None)
    level, reason, observation = outcomes.get(winner, (0, "no_matching_observation", None))
    priority = {"focus": 3, "linked": 2, "search": 1}[relation]
    lexical = terms.score(hits)
    if lexical[1] and _ADDRESS[kind] == 0:
        kind = "explicit_name"
    alternate = kind == "source_separators" and not terms.require_match
    if relation == "search" and (kind in ("different_source", "different_symbol") or alternate):
        rank = address_hint_rank(terms, hits, title, version is not None and task.get("version") == version,
                                 task["updated_seq"], similarity, "superseded_by" in task,
                                 alternate=level if alternate else None)
    else:
        # Повтор того же адреса в заголовке не даёт ещё одного голоса.
        quality = () if _ADDRESS[kind] > 0 else (terms.relevance(lexical, similarity), terms.score(title))
        rank = priority, _ADDRESS[kind], level, quality, "superseded_by" not in task, task["updated_seq"]
    explanation = dict(match=kind, relation=relation, claim=winner, evidence=observation, reason=reason,
                       coverage=lexical[2], updated_seq=task["updated_seq"])
    if similarity is not None:
        explanation["similarity"] = similarity
    return Assessment(rank, decisions, explanation, keys)
