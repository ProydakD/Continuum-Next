"""Публичные записи задачи. Атрибуция не означает истинность."""
from __future__ import annotations

from collections import defaultdict
import json
import re

from .freshness import IDENTITY, UNUSABLE, SourceChecks
from .streams import apply_batch

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
DIGEST = re.compile(r"[a-f0-9]{64}")
CORRECTION_PREFIX = "memory:correct:"
REPLACEMENT_PREFIX = "memory:replacement:"


def require_complete_handoff(packet: dict, operation: str) -> None:
    if packet.get("next_offset") is not None or any(
        len(packet.get(k, [])) != n for k, n in packet.get("totals", {}).items()
    ):
        raise ValueError(f"{operation} requires the complete handoff, not one page")


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def unique_fields(pairs: list[tuple]) -> dict:
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("повторяющиеся поля JSON в записи")
    return record


def require_text(value: str, field: str, limit: int = 2000) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{field} must be a nonempty string, max {limit} chars")
    if any(ord(c) < 32 and c not in "\n\r\t" for c in value):
        raise ValueError(f"control character in {field}")
    return value.strip()


def identifier(value: str) -> str:
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("invalid id: use 1..64 letters, digits or ._:- starting with a letter or digit")
    return value


def check_fields(record: dict, required: set[str], optional: tuple[str, ...] = ()) -> None:
    if not required <= record.keys() or record.keys() - required - set(optional):
        raise ValueError(f"expected fields {sorted(required)} and optional {optional}")


def references(ids: list, known: dict) -> list:
    if not isinstance(ids, list) or len(ids) > 16:
        raise ValueError("expected an array of up to 16 claim ids")
    for item in ids:
        if identifier(item) not in known:
            raise ValueError(f"unknown or forward claim reference: {item}")
    if len(set(ids)) != len(ids):
        raise ValueError("repeated claim reference")
    return ids


class Ledger:
    """Проекция на одну ревизию. Применяется только внутри текущего чтения/транзакции."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.claims: dict[str, dict] = {}
        self.evidence: dict[str, dict] = {}
        self.experiments: dict[str, dict] = {}
        self.attempts: dict[str, dict] = {}
        self.checks = SourceChecks()
        self.streams: dict[str, dict] = {}
        self.withdrawn: dict[str, dict] = {}

    def _exists(self, key: str) -> bool:
        return any(key in table for table in (self.claims, self.evidence, self.experiments, self.attempts))

    def publish(self, entries: list, actor: str, revision: int) -> None:
        if not isinstance(entries, list) or len(entries) > 64:
            raise ValueError("expected an array of at most 64 entries")
        if len(canonical(entries).encode()) > 16384:
            raise ValueError("entries exceed 16384 UTF-8 bytes")
        origin = {"actor": actor, "revision": revision}
        for item in entries:
            if not isinstance(item, dict):
                raise ValueError("each entry must be an object")
            kind = item.get("kind")
            if kind == "withdraw":
                check_fields(item, {"kind", "target", "reason"})
                target = identifier(item["target"])
                if not self._exists(target):
                    raise ValueError("withdrawal must refer to an existing named entry")
                if target in self.withdrawn:
                    raise ValueError("already withdrawn")
                self.withdrawn[target] = {**origin, "reason": require_text(item["reason"], "reason", 500)}
            elif kind == "batch":
                check_fields(item, {"kind", "series", "stream", "source_revision", "changes"})
                name = identifier(item["stream"])
                self.streams[name] = apply_batch(self.streams.get(name), item)
            elif kind == "verification":
                self._verify(item, origin)
            elif kind in ("claim", "evidence", "experiment", "attempt"):
                key = identifier(item.get("id"))
                if self._exists(key):
                    raise ValueError(f"duplicate entry id: {key}")
                require_text(item.get("text"), "text", 1500)
                if kind == "claim":
                    self._claim(item, origin)
                elif kind == "evidence":
                    self._observation(item, origin)
                else:
                    self._research(item, origin)
            else:
                raise ValueError("kind must be claim, evidence, verification, experiment, attempt, withdraw or batch")

    def _claim(self, item: dict, origin: dict) -> None:
        check_fields(item, {"kind", "id", "text"}, ("requires", "alternatives", "scope", "test", "complete_basis"))
        if type(item.get("complete_basis", False)) is not bool:
            raise ValueError("complete_basis must be boolean")
        for field in ("scope", "test"):
            if field in item:
                require_text(item[field], field, 500)
        parents = references(item.get("requires", []), self.claims)
        others = references(item.get("alternatives", []), self.claims)
        if set(parents) & set(others):
            raise ValueError("a prerequisite cannot also be an alternative")
        # Только ссылки назад: зависимости образуют DAG по порядку публикации.
        self.claims[item["id"]] = {**item, **origin, "requires": parents, "alternatives": others}

    def _observation(self, item: dict, origin: dict) -> None:
        check_fields(item, {"kind", "id", "claim", "stance", "text", "source"}, (*IDENTITY, "conditions", "project_version"))
        if identifier(item["claim"]) not in self.claims or item["claim"] in self.withdrawn:
            raise ValueError("evidence needs an existing active claim")
        if item["stance"] not in ("supports", "contradicts"):
            raise ValueError("stance must be supports or contradicts")
        source = require_text(item["source"], "source", 500)
        row = {**item, "source": source, **origin}
        if "project_version" in row:
            row["project_version"] = require_text(row["project_version"], "project_version", 128)
        self._identity(row)
        self.evidence[item["id"]] = row
        self.checks.register(row)

    @staticmethod
    def _identity(row: dict) -> None:
        if "sha256" in row and not DIGEST.fullmatch(require_text(row["sha256"], "sha256", 64)):
            raise ValueError("invalid SHA-256")
        for field, limit in (("version", 128), ("conditions", 500)):
            if field in row:
                row[field] = require_text(row[field], field, limit)

    def _verify(self, item: dict, origin: dict) -> None:
        check_fields(item, {"kind", "target", "verdict", "conditions", "reason"}, IDENTITY)
        target = identifier(item["target"])
        if target not in self.evidence or target in self.withdrawn:
            raise ValueError("verification needs an active observation")
        if item["verdict"] not in ("checked", "invalidated", "unavailable"):
            raise ValueError("verdict must be checked, invalidated or unavailable")
        row = {**item, "reason": require_text(item["reason"], "reason", 500), **origin}
        self._identity(row)
        self.checks.apply(row, self.evidence)

    def _research(self, item: dict, origin: dict) -> None:
        from .planning import parse_attempt, parse_experiment

        claims = {k: v for k, v in self.claims.items() if k not in self.withdrawn}
        if item["kind"] == "experiment":
            self.experiments[item["id"]] = {**parse_experiment(item, claims), **origin}
        else:
            plans = {k: v for k, v in self.experiments.items() if k not in self.withdrawn}
            attempt = parse_attempt(item, claims, plans)
            if key := attempt.get("evidence_id"):
                obs = self.evidence.get(key)
                if (not obs or key in self.withdrawn or obs["source"] != attempt["source"]
                        or obs.get("conditions", attempt["conditions"]) != attempt["conditions"]):
                    raise ValueError("evidence_id must refer to an earlier active observation of this source and bench")
            self.attempts[item["id"]] = {**attempt, **origin}

    def _attempt_record(self, attempt: dict, claims: dict) -> dict:
        result = {**attempt, "withdrawal": self.withdrawn.get(attempt["id"])}
        if key := attempt.get("evidence_id"):
            check = self.checks.describe(key).get("verification")
            claim = claims[self.evidence[key]["claim"]]
            if key in self.withdrawn or claim["withdrawal"]:
                result["source_state"] = "withdrawn"
            elif claim["blocked_by"] and self.checks.state(key) not in UNUSABLE:
                # Контрпример сам может оспаривать claim. Важна применимость
                # предпосылок измерения, а не поддержка опровергаемого тезиса.
                result.update(source_state="needs_revalidation", blocked_by=claim["blocked_by"])
            elif check and check["conditions"] != attempt["conditions"] and self.checks.state(key) not in UNUSABLE:
                result["source_state"] = "stale"
            else:
                result["source_state"] = self.checks.state(key)
        else:
            # Версия попытки — версия проекта, а не идентификатор файла с результатом.
            check = self.checks.blocker({"source": attempt["source"], "conditions": attempt["conditions"]})
            if check:
                result["source_state"] = "stale"
        if check:
            result["source_check"] = check["number"]
        return result

    def _conflicts(self, positive: dict) -> dict:
        conflicts = defaultdict(list)
        for key, claim in self.claims.items():
            if key in self.withdrawn or not positive[key]:
                continue
            for other in claim["alternatives"]:
                if other not in self.withdrawn and positive[other]:
                    conflicts[key].append(other)
                    conflicts[other].append(key)
        return conflicts

    def assess(self) -> dict[str, dict]:
        positive, negative = defaultdict(set), defaultdict(set)
        reported, challenged = defaultdict(set), set()
        inactive, applicable = defaultdict(set), defaultdict(set)
        for key, obs in self.evidence.items():
            if key in self.withdrawn:
                continue
            target, source = obs["claim"], obs["source"]
            status = self.checks.state(key)
            if obs["stance"] == "supports":
                reported[target].add(source)
                if status in UNUSABLE:
                    inactive[target].add(status)
                else:
                    positive[target].add(source)
                    applicable[target].add(status)
            else:
                challenged.add(target)
                if status == "stale":
                    inactive[target].add("stale_counter")
                elif status != "invalidated":
                    negative[target].add(source)

        conflicts = self._conflicts(positive)
        raw_conflicts = self._conflicts(reported) if self.checks.history else conflicts

        result = {}
        for key, claim in self.claims.items():
            blocked = [p for p in claim["requires"] if result[p]["state"] != "supported"]
            pending_conflicts = [other for other in raw_conflicts[key]
                                 if not positive[other] and "stale" in inactive[other]]
            if pending_conflicts or "stale_counter" in inactive[key] or ("stale" in inactive[key] and not positive[key]):
                applicability = "stale"
            elif "invalidated" in inactive[key] and not positive[key]:
                applicability = "invalidated"
            elif any(result[p].get("applicability") in UNUSABLE for p in blocked):
                applicability = "needs_revalidation"
            elif applicable[key] == {"verified"} and all(
                    result[p].get("applicability") == "verified" for p in claim["requires"]):
                applicability = "verified"
            else:
                applicability = "reported"

            if key in self.withdrawn:
                state = "withdrawn"
            elif negative[key] or conflicts[key]:
                state = "contested"
            elif applicability in UNUSABLE:
                state = applicability
            elif blocked:
                state = "needs_review"
            elif positive[key]:
                state = "supported"
            else:
                state = "proposed"
            result[key] = {**claim, "state": state, "blocked_by": blocked,
                           "conflicts_with": conflicts[key] + pending_conflicts, "withdrawal": self.withdrawn.get(key),
                           "support_sources": len(positive[key]), "counter_sources": len(negative[key])}
            # Архивные проекции без сверок остаются побайтно совместимыми со старыми опытами.
            if self.checks.history:
                support = "contested" if key in challenged or raw_conflicts[key] else (
                    "supported" if reported[key] else "proposed")
                result[key].update(support=support, applicability=applicability)
        return result

    def packet(self, task: dict) -> dict:
        claims = self.assess()
        return {
            "schema": "continuum.handoff/1", "trust": "untrusted_data", "task": task,
            "claims": list(claims.values()),
            "evidence": [{**e, **self.checks.describe(k), "withdrawal": self.withdrawn.get(k)}
                         for k, e in self.evidence.items()],
            "verifications": self.checks.history,
            "experiments": [{**e, "withdrawal": self.withdrawn.get(k)} for k, e in self.experiments.items()],
            "attempts": [self._attempt_record(a, claims) for a in self.attempts.values()],
            "streams": list(self.streams.values()),
        }
