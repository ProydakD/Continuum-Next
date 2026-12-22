"""Публикация через публичный API Store, независимые ветви и проверяемые квитанции."""
from __future__ import annotations

import json
from pathlib import Path

from continuum_next import Store

from .protocol import digest, encode, require
from .public import binding

PROJECT = "transfer-v2"


def _sample(row):
    return [dict(kind="claim", id="sample." + row["id"], text="reading"),
            dict(kind="evidence", id=row["id"], claim="sample." + row["id"], source=row["source"],
                 conditions=row["environment"], version=row["version"], stance="supports", text=encode(row))]


def check_receipt(receipt, prefix=()):
    """Аудит переносимой записи без подключения к временному профилю."""
    heads, revisions = {}, {}
    events = [*prefix, *receipt["events"]]
    for seq, event in enumerate(events, 1):
        key = event["task_id"]
        require(event["seq"] == seq and event["revision"] == revisions.get(key, 0) + 1
                and event["previous"] == heads.get(key, "0" * 64)
                and event["workspace"] == "lab"
                and event["digest"] == digest({k: v for k, v in event.items() if k != "digest"}),
                "journal event drift")
        heads[key], revisions[key] = event["digest"], event["revision"]
    require(receipt["audit"] == dict(tasks=len(heads), events=len(events), workspace="lab",
                                      anchor=digest(dict(workspace="lab", heads=heads))), "journal anchor drift")
    return events


class Journal:
    def __init__(self, path: Path, *, tasks=(), create=True):
        self.db = Store(path, actor="author", strict=True, create=create)
        self.tasks = list(tasks)

    def fork(self, name):
        target = self.db.path.with_name(name + ".sqlite3")
        self.db.backup(target)
        child = Journal(target, tasks=self.tasks, create=False)
        require(child.db.audit() == self.db.audit(), "fork differs from frozen snapshot")
        return child

    def receipt(self, prefix=()):
        records = self.db.changes(after_seq=len(prefix), limit=100)
        require(not records["has_more"], "journal exceeds protocol limit")
        result = dict(audit=self.db.audit(), events=records["events"])
        check_receipt(result, prefix)
        return result

    def neighbor(self, source):
        task = self.db.create_task("independent", "control", "observe", version=PROJECT)["id"]
        self.db.claim_task(task, expected_revision=1)
        self.db.finish_task(task, "separate", expected_revision=2, conclusions=["neighbor"], entries=[
            dict(kind="claim", id="neighbor", text="control"),
            dict(kind="evidence", id="initial", claim="neighbor", source=source["source"],
                 version="before", conditions=source["environment"], stance="supports", text="initial")])

    def begin(self, lab, plan):
        task = self.db.create_task("Study", "measure", "choose", version=PROJECT)["id"]
        self.db.claim_task(task, expected_revision=1)
        entries = [e for row in lab["initial"] for e in _sample(row)]
        self.db.checkpoint_task(task, "probe", encode(plan), expected_revision=2, entries=entries, release=False)
        self.tasks.append(task)
        return task

    def predict(self, task, observation, proposal):
        self.db.checkpoint_task(task, "calibrate", encode(proposal), expected_revision=3,
                                entries=_sample(observation), release=False)

    def finish(self, task, calibration, rule, outcome):
        entries = _sample(calibration) if calibration else []
        if rule is not None:
            entries += [dict(kind="claim", id="verified", text=encode(rule),
                             requires=["sample." + i for i in rule["basis"]]),
                        dict(kind="evidence", id="proof", claim="verified", text="calibrated",
                             source=rule["source"], version=rule["version"], conditions=rule["environment"],
                             stance="supports")]
        self.db.finish_task(task, outcome, expected_revision=4 if calibration else 3, entries=entries,
                            conclusions=["verified"] if rule else [])
        if rule is not None:
            key = "source." + rule["source"]
            previous = self.db.project_rules(key=key)["rules"]
            self.db.publish_rule(key, encode(rule), kind="constraint", scope=rule["environment"],
                                 source=rule["source"], version=rule["version"], conditions=rule["environment"],
                                 reason="independent calibration", origin_task=task, origin_evidence="proof",
                                 expected_revision=previous[0]["revision"] if previous else 0)

    def read(self, inputs):
        """Отдельный читатель не получает планы, прогнозы, отозванный текст или ID задач."""
        reader = Store(self.db.path, actor="reader", strict=True, create=False)
        history = []
        for key in self.tasks:
            for obs in reader.handoff(key)["evidence"]:
                if obs["id"] != "proof":
                    raw = json.loads(obs["text"])
                    require((obs["source"], obs["version"], obs["conditions"], obs["id"]) ==
                            (raw["source"], raw["version"], raw["environment"], raw["id"]), "measurement drift")
                    history.append(raw)
        visible = []
        for row in reader.project_rules(version=PROJECT)["rules"]:
            result = reader.context(task_id=row["id"], version=PROJECT, conditions=row["conditions"],
                                    for_use=True, max_bytes=65536)
            require(not result["truncated"], "reader truncation")
            claim, = [c for c in result["matches"][0]["claims"] if c["id"] == "rule"]
            require((claim["action"] == "use") == row["usable"], "focus/rule disagreement")
            if not row["usable"]:
                continue
            rule = json.loads(row["text"])
            refs = rule["basis"]
            require(row["origin"]["task_id"] in self.tasks and claim["text"] == row["text"]
                    and binding(rule) == dict(source=row["source"], version=row["version"],
                                               environment=row["conditions"])
                    and set(row["origin"]["basis"].values()) == {*refs, *("sample." + r for r in refs)}
                    and refs == [r["id"] for r in history if binding(r) == binding(rule)], "basis drift")
            visible.append(rule)
        result = [rule for i in inputs for rule in visible if binding(i) == binding(rule)]
        require(len(result) == len(visible), "active rule is not bound to current inputs")
        return history, result

    def change(self, previous, current):
        change = dict(source=current["source"], conditions=current["environment"], reason="revision",
                      previous_version=previous, version=current["version"])
        plan = self.db.impact(**change)
        require(plan["affected_tasks"] > 0, "change missed the source")
        result = self.db.impact(**change, confirm=plan["digest"])
        require(result["status"] == "applied", "unconfirmed change")
        return dict(source=current["source"], plan=plan["digest"], tasks=result["affected_tasks"])
