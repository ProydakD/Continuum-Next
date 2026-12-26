"""Последовательная спецификация Journal/1: только логические ответы, не БД."""

from collections import defaultdict
from copy import deepcopy

from .encoding import canonical


class Journal:
    """События хранятся по порядку приёма. Чтение восстанавливает заданный префикс."""

    def __init__(self):
        self._events = []
        self._ids = {}
        self._parents = {}
        self._withdrawn = set()

    def apply(self, event: dict) -> dict:
        event_id = event["id"]
        number = self._ids.get(event_id)
        if number is not None:
            if canonical(self._events[number - 1]) != canonical(event):
                raise ValueError("ID reused with different event")
            return {"rev": number, "repeated": True}

        if event["op"] == "withdraw":
            target = event["target"]
            prior = self._ids.get(target)
            if not prior or self._events[prior - 1]["op"] != "put" or target in self._withdrawn:
                raise ValueError("withdraw requires an active observation")
            self._withdrawn.add(target)
        elif event["op"] == "put":
            scope = event["scope"]
            key = (scope, event["key"])
            parents = tuple(event.get("requires", []))
            if len(set(parents)) != len(parents) or len(parents) > 8:
                raise ValueError("invalid parent list")
            if any((scope, parent) not in self._parents for parent in parents):
                raise ValueError("unknown prerequisite")
            if self._parents.get(key, parents) != parents:
                raise ValueError("changing prerequisites")
            self._parents[key] = parents
        else:
            raise ValueError("not a write")

        self._events.append(deepcopy(event))
        self._ids[event_id] = len(self._events)
        return {"rev": len(self._events), "repeated": False}

    def query(self, request: dict) -> dict:
        op = request["op"]
        head = len(self._events)
        rev = request.get("at", head)
        if request.get("cursor", head) != head or not 0 <= rev <= head:
            return {"rev": head, "error": "stale_cursor"}
        if op == "audit":
            rebuilt = self.reopen()
            return {"rev": head, "ok": rebuilt.__dict__ == self.__dict__}
        if op == "changes":
            after = request.get("after", 0)
            if not 0 <= after <= rev:
                return {"rev": head, "error": "stale_cursor"}
            end = min(rev, after + request.get("limit", 20))
            return {"rev": rev, "events": deepcopy(self._events[after:end]), "next": end if end < rev else None}

        prefix = self._events[:rev]
        removed = {e["target"]: n for n, e in enumerate(prefix, 1) if e["op"] == "withdraw"}
        if op in ("history", "facts"):
            fields = ("scope", "version", "conditions", "source", "source_version", "key")
            filters = {name: request[name] for name in fields if name in request}
            rows = []
            for n, event in enumerate(prefix, 1):
                if event["op"] != "put" or any(event[k] != v for k, v in filters.items()):
                    continue
                dead = removed.get(event["id"])
                if op == "history" or dead is None:
                    rows.append({"event": deepcopy(event), "rev": n, "withdrawn": dead})
            return {"rev": rev, "rows": rows}

        # Первое появление каждого ключа уже топологически упорядочено.
        parents = {}
        live = set()
        compatible = defaultdict(list)
        for n, event in enumerate(prefix, 1):
            if event["op"] != "put" or event["scope"] != request["scope"]:
                continue
            key = event["key"]
            parents[key] = event.get("requires", [])
            if event["id"] in removed:
                continue
            live.add(key)
            if op == "select" and (event["version"], event["conditions"]) == (request["version"], request["conditions"]):
                compatible[key].append({"rev": n, "id": event["id"]})

        if op == "impact":
            affected = {request["key"]}
            for key, dependencies in parents.items():
                if not affected.isdisjoint(dependencies):
                    affected.add(key)
            return {"rev": rev, "keys": sorted(affected - {request["key"]})}
        if op != "select":
            raise ValueError("unsupported operation")

        def select(key):
            row = {"key": key, "action": "recheck", "basis": []}
            if key not in parents:
                return {**row, "action": "exclude", "reason": "missing"}
            if key not in live:
                return {**row, "reason": "withdrawn"}
            if key not in compatible:
                return {**row, "reason": "context"}
            required = set()
            pending = [key]
            while pending:
                current = pending.pop()
                if current in required:
                    continue
                if current not in compatible:
                    return {**row, "reason": "prerequisite"}
                required.add(current)
                pending.extend(parents[current])
            basis = [proof for ancestor in required for proof in compatible[ancestor]]
            return {**row, "action": "use", "reason": None, "basis": sorted(basis, key=lambda p: p["rev"])}

        return {"rev": rev, "rows": [select(key) for key in request["keys"]]}

    def reopen(self):
        rebuilt = Journal()
        for event in self._events:
            rebuilt.apply(event)
        return rebuilt


def replay(commands) -> list:
    journal = Journal()
    replies = []
    for command in commands:
        if command["op"] == "reopen":
            journal = journal.reopen()
        elif command["op"] in ("put", "withdraw"):
            replies.append(journal.apply(command))
        else:
            replies.append(journal.query(command))
    return replies
