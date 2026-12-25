"""Публичные процессы: нет импорта генератора, сертификатов, истин и оценок."""

from concurrent.futures import ProcessPoolExecutor
from itertools import repeat
import sqlite3

from .ledger import Index, digest, require, store
from .policy import ARMS, Model
from .storage import transfer


BACKENDS = {"PROV": "memory", "SQL": "sql"}


def plan_one(job, scratch):
    trial, visible = job["trial"], job["visible"]
    arms, storage = {}, {}
    for arm in ARMS:
        view = visible
        if arm in BACKENDS:
            try:
                restored, profile = transfer(visible["history"], BACKENDS[arm], scratch)
            except (OSError, sqlite3.Error) as error:
                # Только зарегистрированный сбой IO. Повреждение данных или
                # программная ошибка останавливают серию, а не превращаются в ноль.
                arms[arm] = {"missing": type(error).__name__}
                continue
            storage[arm] = profile
            view = dict(visible, history=restored)
        arms[arm] = Model(view, exhaustive=arm == "EXHAUSTIVE").plan(arm)
    return dict(trial=trial, assignment_sha256=digest(job), arms=arms, storage=storage,
                lineage=Model(visible).lineage())


def plan(out, scratch, workers):
    public = out / "public"
    with Index(public / "assignments.jsonl") as entries:
        jobs = (entries[trial] for trial in entries.keys)
        target = public / "plans.jsonl"
        if workers == 1:
            return store(target, (plan_one(job, scratch) for job in jobs))
        with ProcessPoolExecutor(workers) as pool:
            return store(target, pool.map(plan_one, jobs, repeat(scratch), chunksize=4))


def answer_one(job, plans, readings):
    trial, visible = job["trial"], job["visible"]
    require(readings["trial"] == trial == plans["trial"], "trial changed")
    require(set(readings["arms"]) == set(plans["arms"]) == set(ARMS), "arm roster changed")
    require(plans["assignment_sha256"] == digest(job), trial)
    require(readings["plans_sha256"] == digest(plans), trial)
    instruments = {p["id"]: p for p in visible["probes"]}
    arms = {}
    for arm in ARMS:
        decision, receipt = plans["arms"][arm], readings["arms"][arm]
        if "missing" in decision:
            require(receipt is None, "measurement after IO failure")
            arms[arm] = decision
            continue
        probe = decision["probe"]
        value = None
        if probe is None:
            require(receipt is None, "unrequested measurement")
        else:
            instrument = instruments[probe]
            expected = digest([trial, arm, readings["plans_sha256"], probe])
            require(isinstance(receipt, dict) and receipt["id"] == expected
                    and receipt["probe"] == probe and all(receipt[k] == instrument[k]
                    for k in ("kind", "cost", "origin")), "stale or foreign measurement")
            value = receipt["value"]
            require(type(value) is int and 0 <= value <= len(instrument["parts"]), "invalid reading")
        # Каждой ветви — один исход её зафиксированной пробы и только он.
        arms[arm] = Model(visible, exhaustive=arm == "EXHAUSTIVE").answer(arm, probe, value)
    return dict(trial=trial, readings_sha256=digest(readings), arms=arms)


def answer(out):
    public = out / "public"
    with (Index(public / "assignments.jsonl") as jobs, Index(public / "plans.jsonl") as plans,
          Index(public / "readings.jsonl") as readings):
        jobs.match(plans, readings)
        return store(public / "runs.jsonl", (answer_one(jobs[k], plans[k], readings[k])
                                             for k in jobs.keys))
