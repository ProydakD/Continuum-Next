"""Эталон Journal/1: только список событий. На запросе заново читаем весь префикс."""

from copy import deepcopy
from hashlib import sha256
import json


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(obj):
    return sha256(canonical(obj)).hexdigest()


def _observations(events):
    # Никакого сохранённого состояния между двумя запросами.
    rows = {}
    for revision, event in enumerate(events, 1):
        if event["op"] == "put":
            rows[event["id"]] = dict(event=event, rev=revision, withdrawn=None)
        else:
            rows[event["target"]]["withdrawn"] = revision
    return list(rows.values())


def _in_scope(rows, scope):
    # Первый put любого предка по контракту раньше первого put потомка.
    groups = {}
    for row in rows:
        event = row["event"]
        if event["scope"] == scope:
            groups.setdefault(event["key"], []).append(row)
    return groups


def _impact(groups, key):
    descendants = set()
    for name, group in groups.items():
        parents = group[0]["event"].get("requires", [])
        if key in parents or descendants.intersection(parents):
            descendants.add(name)
    return sorted(descendants)


def _select(groups, query):
    # Индукция по моменту первого появления утверждений, не поиск путей от цели.
    selected = {}
    for key, group in groups.items():
        active = [r for r in group if r["withdrawn"] is None]
        own = {r["rev"]: r["event"]["id"] for r in active
               if all(r["event"][k] == query[k] for k in ("version", "conditions"))}
        parents = group[0]["event"].get("requires", [])
        if not active:
            reason = "withdrawn"
        elif not own:
            reason = "context"
        elif any(selected[parent][0] for parent in parents):
            reason = "prerequisite"
        else:
            reason = None
            for parent in parents:
                own.update(selected[parent][1])
        selected[key] = reason, own if reason is None else {}
    output = []
    for key in query["keys"]:
        reason, basis = selected.get(key, ("missing", {}))
        action = "exclude" if reason == "missing" else "recheck" if reason else "use"
        output.append(dict(key=key, action=action, reason=reason,
                           basis=[dict(id=basis[r], rev=r) for r in sorted(basis)]))
    return output


class Replay:
    def __init__(self):
        self.events = []

    def apply(self, event):
        for rev, previous in enumerate(self.events, 1):
            if previous["id"] == event["id"]:
                if canonical(previous) != canonical(event):
                    raise ValueError("ID reused")
                return dict(rev=rev, repeated=True)
        if event["op"] == "withdraw":
            target = event["target"]
            if not any(e["id"] == target and e["op"] == "put" for e in self.events):
                raise ValueError("missing observation")
            if any(e.get("target") == target for e in self.events):
                raise ValueError("withdrawn observation")
        elif event["op"] == "put":
            keys = {e["key"]: e.get("requires", []) for e in self.events
                    if e.get("scope") == event["scope"]}
            parents = event.get("requires", [])
            if len(parents) > 8 or len(set(parents)) != len(parents) or set(parents) - keys.keys():
                raise ValueError("invalid predecessors")
            if keys.get(event["key"], parents) != parents:
                raise ValueError("changed predecessors")
        else:
            raise ValueError("unknown event")
        self.events.append(deepcopy(event))
        return dict(rev=len(self.events), repeated=False)

    def query(self, request):
        head = len(self.events)
        at = request.get("at", head)
        op = request["op"]
        after = request.get("after", 0) if op == "changes" else 0
        if request.get("cursor", head) != head or not 0 <= after <= at <= head:
            return dict(rev=head, error="stale_cursor")
        events = self.events[:at]
        if op == "changes":
            end = min(at, after + request.get("limit", 20))
            return dict(rev=at, events=deepcopy(events[after:end]), next=end if end < at else None)
        if op == "audit":
            # Образ списка без физической порчи. Реальный audit ветви обязателен.
            return dict(rev=head, ok=True)
        rows = _observations(events)
        if op in ("history", "facts"):
            filters = set(request) - {"op", "at", "cursor"}
            return dict(rev=at, rows=[deepcopy(row) for row in rows
                        if (op == "history" or row["withdrawn"] is None)
                        and all(row["event"][k] == request[k] for k in filters)])
        groups = _in_scope(rows, request["scope"])
        if op == "impact":
            return dict(rev=at, keys=_impact(groups, request["key"]))
        if op == "select":
            return dict(rev=at, rows=_select(groups, request))
        raise ValueError("unknown request")


def exercise(journal, request):
    method = journal.apply if request["op"] in ("put", "withdraw") else journal.query
    return method(request)


def expected(flow):
    replay = Replay()
    return [exercise(replay, c) for c in flow if c["op"] != "reopen"]
