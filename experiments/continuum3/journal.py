"""Изолированная память одного мира. Только публичный API Continuum 2.3."""
from __future__ import annotations

import json
from pathlib import Path

from continuum_next import Store

PROJECT = "pilot"
NEIGHBOR = "continuum.private.control"
RULE_FIELDS = {"source", "version", "environment", "basis", "a0", "b0", "a1", "b1"}


def _json(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _events(store: Store, after=0):
    events = []
    while True:
        page = store.changes(after, limit=100)
        events.extend(page["events"])
        if not page["has_more"]:
            return events
        after = page["next_seq"]


def _snapshot(store: Store):
    audit = store.audit()
    events = _events(store)
    if len(events) != audit["events"]:
        raise ValueError("incomplete event journal")
    revisions = {event["task_id"]: event["revision"] for event in events}
    return dict(audit=audit, revisions=revisions, events=events)


def _identity(item):
    return item["source"], item["version"], item["environment"]


def _entries(observations, rule):
    by_id = {obs["ref"]: obs for obs in observations}
    if not observations or len(by_id) != len(observations) or any(
            obs["source"] == NEIGHBOR for obs in observations):
        raise ValueError("invalid or duplicate observation")
    basis = [] if rule is None else rule["basis"]
    if rule is not None and (set(rule) != RULE_FIELDS or not basis or len(set(basis)) != len(basis) or any(
            ref not in by_id or by_id[ref]["y"] is None or _identity(by_id[ref]) != _identity(rule)
            for ref in basis)):
        raise ValueError("rule references missing or mismatched measurements")
    entries = []
    for ref, obs in by_id.items():
        claim = "sample." + ref
        entries.append(dict(kind="claim", id=claim, text="measurement"))
        if obs["y"] is None:
            entries.append(dict(kind="attempt", id=ref, text="probe", hypotheses=[claim],
                                version=PROJECT, conditions=obs["environment"], seconds=0, cost=0,
                                status="failed", result=_json(obs), source=obs["source"],
                                retry_when="stand available"))
        else:
            entries.append(dict(kind="evidence", id=ref, claim=claim, text=_json(obs), stance="supports",
                                version=obs["version"], source=obs["source"], conditions=obs["environment"]))
    if rule is not None:
        # Все явно указанные измерения обязательны, а не взаимозаменяемы.
        entries.extend([dict(kind="claim", id="calibrated", text=_json(rule),
                             requires=["sample." + ref for ref in basis]),
                        dict(kind="evidence", id="check", claim="calibrated", text=_json(basis),
                             stance="supports", source=rule["source"], version=rule["version"],
                             conditions=rule["environment"])])
    return entries


def _rules(store):
    result = {}
    for row in store.project_rules(version=PROJECT)["rules"]:
        if not row["usable"]:
            continue
        rule = json.loads(row["text"])
        basis = row["origin"]["basis"].values()
        if (set(rule) != RULE_FIELDS or _identity(rule) != (row["source"], row["version"], row["conditions"])
                or set(basis) != {*rule["basis"], *("sample." + ref for ref in rule["basis"])}):
            raise ValueError("published rule differs from its stored basis")
        result[row["key"]] = rule
    return dict(sorted(result.items()))


def _record(store, episode, observations, rule, attempt):
    entries = _entries(observations, rule)
    key = f"episode.{episode}"
    task = store.create_task(key, "calibration", "record attempt", version=PROJECT)["id"]
    saved = store.claim_task(task, expected_revision=1)
    # Полный прогноз и опровержение остаются в истории, не в выдаче читателю.
    raw = _json(attempt)
    for i in range(0, len(raw), 3500):
        saved = store.checkpoint_task(task, "calibration", "[" + raw[i:i + 3500] + "]",
                                      expected_revision=saved["revision"], release=False)
    store.finish_task(task, "recorded", expected_revision=saved["revision"], entries=entries,
                      conclusions=["calibrated"] if rule is not None else [])
    if rule is not None:
        old = store.project_rules(key=key)["rules"]
        store.publish_rule(key, _json(rule), kind="constraint", scope=rule["environment"],
                           reason="calibration", origin_task=task, origin_evidence="check",
                           source=rule["source"], version=rule["version"], conditions=rule["environment"],
                           expected_revision=old[0]["revision"] if old else 0)
    actual = _rules(store).get(key)
    if _json(actual) != _json(rule):
        raise ValueError("published rule differs from readback")
    return actual


def _change(store, before, version):
    source, previous, conditions = before
    kwargs = dict(source=source, version=version, previous_version=previous,
                  conditions=conditions, reason="revision")
    plan = store.impact(**kwargs)
    return store.impact(**kwargs, confirm=plan["digest"])


class Journal:
    def __init__(self, root: Path):
        root.mkdir(parents=True, exist_ok=True)
        if root.is_symlink() or any(root.iterdir()):
            raise ValueError("journal requires an empty temporary directory")
        self.root = root
        self.store = Store(root / "writer.sqlite3", strict=True, actor="writer")
        self.frozen = None
        self.changed = None
        self.recovery = None
        self.episodes = []
        self.published = []

    def publish(self, episode: int, observations: list[dict], rule: dict | None, attempt: dict):
        if self.frozen or type(episode) is not int or episode != len(self.episodes) or episode not in (0, 1):
            raise ValueError("publish episodes 0 and 1 once, before freeze")
        if episode == 0 and (not attempt.get("new_version") or not observations or
                             attempt["new_version"] == observations[0]["version"]):
            raise ValueError("expected a replacement version")
        actual = _record(self.store, episode, observations, rule,
                         {k: v for k, v in attempt.items() if k != "new_version"})
        self.episodes.append((_identity(actual or observations[0]), attempt.get("new_version")))
        if actual is not None:
            self.published.append(_json(actual))
        return actual

    def observations(self):
        result = []
        for event in _events(self.store):
            if event["action"] != "completed":
                continue
            for row in event["payload"]["entries"]:
                if row["kind"] == "attempt":
                    result.append(json.loads(row["result"]))
                elif row["kind"] == "evidence" and row["claim"].startswith("sample."):
                    result.append(json.loads(row["text"]))
        return result

    def read(self) -> list[dict]:
        actual = list(_rules(self.store).values())
        if [_json(rule) for rule in actual] != self.published:
            raise ValueError("journal readback differs from publication")
        return actual

    def freeze(self) -> dict:
        if self.frozen is None:
            self.read()
            # Контроль действительно меняется, но не используется ни одним правилом.
            task = self.store.create_task("control", "independent", "check", version=PROJECT)["id"]
            self.store.claim_task(task, expected_revision=1)
            self.store.finish_task(task, "control", expected_revision=2, conclusions=["control"], entries=[
                dict(kind="claim", id="control", text="control"),
                dict(kind="evidence", id="control.obs", claim="control", text="control", source=NEIGHBOR,
                     version="1", conditions="control", stance="supports")])
            self.frozen = self.store.backup(self.root / "frozen.sqlite3")
        return _snapshot(Store(self.frozen, strict=True, create=False))

    def _copy(self, name):
        if self.frozen is None:
            raise ValueError("freeze the journal before branching")
        source = Store(self.frozen, create=False, strict=True)
        copy = Store(source.backup(self.root / f"{name}.sqlite3"), create=False, strict=True, actor=name)
        copy.audit(anchor=source.audit()["anchor"])
        return copy

    def forks(self):
        if len(self.episodes) != 2 or self.changed is not None:
            raise ValueError("fork once after both episodes")
        changed, neighbor = self._copy("changed"), self._copy("neighbor")
        original = _rules(changed)
        before, version = self.episodes[0]
        old = changed.project_rules(key="episode.0")["rules"]
        base = changed.audit()
        impact = _change(changed, before, version)
        control = _change(neighbor, (NEIGHBOR, "1", "control"), "2")
        current, adjacent = _rules(changed), _rules(neighbor)
        if adjacent != original or current != {k: v for k, v in original.items() if k != "episode.0"}:
            raise ValueError("unexpected rules after source change")
        historical = False
        if old:
            previous = changed.handoff(old[0]["id"], revision=old[0]["revision"])
            historical = previous == self.store.handoff(old[0]["id"], revision=old[0]["revision"]) and (
                json.loads(previous["task"]["rule"]["text"]) == original["episode.0"])
            if not historical:
                raise ValueError("historical rule changed")
        self.changed = changed
        return dict(changed=list(current.values()), neighbor=list(adjacent.values()), historical=historical,
                    next_source=impact["changes"][0]["source"], base=base, impact=impact, control=control,
                    changed_events=_events(changed, base["events"]), neighbor_events=_events(neighbor, base["events"]),
                    changed_audit=changed.audit(), neighbor_audit=neighbor.audit())

    def recover(self, observations, rule, attempt):
        if self.changed is None or self.recovery is not None:
            raise ValueError("recovery requires a fresh changed copy")
        (source, _, env), version = self.episodes[0]
        if rule is not None and _identity(rule) != (source, version, env):
            raise ValueError("recovery needs the changed source version")
        start = self.changed.audit()["events"]
        _record(self.changed, 0, observations, rule, attempt)
        self.recovery = dict(events=_events(self.changed, start), audit=self.changed.audit())
        return list(_rules(self.changed).values())
