"""Применимость наблюдений на конкретной ревизии. Внешних чтений здесь нет."""
from __future__ import annotations

from collections import defaultdict


IDENTITY = ("sha256", "version")
UNUSABLE = frozenset({"stale", "invalidated", "needs_revalidation"})


class SourceChecks:
    """Источник идентифицируется точной меткой внутри одной задачи, не путём к файлу."""

    def __init__(self) -> None:
        self.history: list[dict] = []
        self._sources: dict[str, list[str]] = defaultdict(list)
        self._current: dict[str, dict[str, dict]] = defaultdict(dict)
        self._changed: dict[str, set[str]] = defaultdict(set)
        self._wrong_conditions: dict[str, dict[str, dict]] = defaultdict(dict)
        self._marks: dict[str, tuple[str, dict]] = {}

    def register(self, observation: dict) -> None:
        key, source = observation["id"], observation["source"]
        self._sources[source].append(key)
        # Поздно опубликованная копия старого замера не обходит уже известную смену версии.
        if check := self.blocker(observation):
            self._marks[key] = ("stale", check)

    def blocker(self, row: dict) -> dict | None:
        """Первая несовместимая сверка для наблюдения или непривязанной ссылки."""
        source = row["source"]
        for field, check in self._current.get(source, {}).items():
            if self._mismatch(row, field, check):
                return check
        conditions = self._wrong_conditions.get(source, {})
        if "conditions" in row:
            return conditions.get(row["conditions"])
        return next(iter(conditions.values()), None)

    def _mismatch(self, row: dict, field: str, check: dict) -> bool:
        if check["verdict"] == "unavailable":
            return True
        if field in row:
            return row[field] != check[field]
        # Утраченная привязка к изменившемуся источнику не является независимым голосом.
        return field in self._changed.get(row["source"], ())

    def state(self, key: str) -> str:
        return self._marks[key][0] if key in self._marks else "reported"

    def describe(self, key: str) -> dict:
        if key not in self._marks:
            return {"applicability": "reported"} if self.history else {}
        status, check = self._marks[key]
        return {"applicability": status, "verification": check}

    def apply(self, check: dict, evidence: dict) -> None:
        target = check["target"]
        row = evidence[target]
        source = row["source"]
        if self.state(target) == "invalidated":
            raise ValueError("invalidated observation: publish a replacement with a new id")
        observed = {name for name in IDENTITY if name in check}
        expected = {name for name in IDENTITY if name in row}
        verdict = check["verdict"]
        if verdict == "checked":
            if not expected or expected != observed:
                raise ValueError("a check needs exactly the observation's sha256 and/or version")
        elif observed:
            raise ValueError("only a checked observation accepts version or sha256")
        item = {**check, "source": source, "number": len(self.history) + 1}
        self.history.append(item)
        if verdict == "invalidated":
            self._marks[target] = ("invalidated", item)
            return

        # Один изменившийся экспорт затрагивает все наблюдения, привязанные к его
        # старым байтам. Совпадение само по себе НЕ подтверждает соседние записи.
        current = self._current[source]
        if verdict == "unavailable":
            current["missing"] = item
        else:
            current.pop("missing", None)
            # Не подтверждаем старые условия дубликатом. Явно другой стенд независим.
            if "conditions" in row:
                unavailable = self._wrong_conditions[source]
                if row["conditions"] != item["conditions"]:
                    unavailable[row["conditions"]] = item
                else:
                    unavailable.pop(row["conditions"], None)
            for name in IDENTITY:
                if name in observed:
                    prior = current.get(name)
                    if ((prior and prior[name] != item[name])
                            or any(name in evidence[k] and evidence[k][name] != item[name]
                                   for k in self._sources[source])):
                        self._changed[source].add(name)
                    current[name] = item
        for key in self._sources[source]:
            if self.state(key) == "invalidated":
                continue
            mismatch = self.blocker(evidence[key])
            if mismatch:
                self._marks[key] = ("stale", mismatch)
            elif key == target:
                state = "verified" if item["actor"] != row["actor"] else "matched"
                self._marks[key] = (state, item)
