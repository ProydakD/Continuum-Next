"""Два журнала измерений в одной рабочей области. Только одноразовый стенд.

python -B -X utf8 -m examples.planning_session demo
python -B -X utf8 -m examples.planning_session prepare NEW_DIRECTORY [--dispute]
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from continuum_next import ConflictError, Store

TARGET = {"version": "v1", "conditions": "bench"}
SENSORS = ("north", "south", "west")
SCOPE = "stock.signal"


def journal(root: Path, actor="operator") -> Store:
    return Store(root / "bench.db", actor=actor, watch=root / "watch.json")


def experiments():
    for key in SENSORS:
        yield dict(kind="claim", id=key, text=f"Сработал датчик {key}", scope=SCOPE)
    for cost, key in enumerate(SENSORS, 1):
        yield dict(kind="experiment", id=f"test.{key}", text=f"Проверить сигнал {key}", **TARGET,
                   seconds=2, cost=cost, risk=1, hypotheses=list(SENSORS), outcomes=[
                       dict(id="on", excludes=[other for other in SENSORS if other != key]),
                       dict(id="off", excludes=[key]),
                   ])


def prepare(root: Path):
    root.mkdir(exist_ok=False)
    sources = []
    for key, value in zip((*SENSORS, "archive", "stage"), (b"0", b"0", b"1", b"1", b"0"), strict=True):
        (root / key).write_bytes(value)
        env = "stage" if key == "stage" else TARGET["conditions"]
        sources.append(dict(kind="file", path=key, source=key, conditions=env))
    watch = dict(workspace="lab", sources=sources)
    (root / "watch.json").write_text(json.dumps(watch), encoding="utf-8")
    store = journal(root)

    def start(label, required):
        uid = store.create_task(label, "Найти сигнал", "Измерить", version=TARGET["version"],
                                required_conclusions=required)["id"]
        store.claim_task(uid, expected_revision=1)
        store.checkpoint_task(uid, "Измерить", "Планы опубликованы", expected_revision=2,
                              release=False, entries=list(experiments()))
        return uid

    prior = start("Калибровка", None)
    uid = start("Текущая проверка", ["west"])
    bindings = [dict(task_id=task, experiment=f"test.{key}", method=f"read.{key}",
                     hit=["on"], miss=["off"])
                for task, key in [(uid, name) for name in SENSORS] + [(prior, "south")]]
    # Связь задаёт оператор, а не содержимое отчёта, имя метода или позиция в массиве.
    policy = dict(workspace="lab", task_id=uid, scope=SCOPE, **TARGET, bindings=bindings,
                  confirmations=[dict(experiment="test.west", outcome="on", hypothesis="west")])
    (root / "policy.json").write_text(json.dumps(policy, indent=2) + "\n", encoding="utf-8")
    return uid, prior, policy


def _sample(root, sensor, source, conditions, suffix):
    sample = (root / source).read_bytes()
    if sample not in (b"0", b"1"):
        raise ValueError("unexpected sensor format")
    return dict(kind="evidence", id=f"sample.{sensor}{suffix}", source=source, claim=sensor,
                text="Контрольный замер", stance="supports" if sample == b"1" else "contradicts",
                sha256=sha256(sample).hexdigest(), conditions=conditions, project_version=TARGET["version"])


def measure(root: Path, sensor: str, *, archive=False, suffix="", plan=None):
    """Реальная локальная проверка одного заранее известного канала, не исполнение записи."""
    if sensor not in SENSORS or (archive and sensor != "south"):
        raise ValueError("unexpected channel")
    if plan is None:
        # Начальные замеры по планам стенда, до запроса прямой проверки.
        plan = next(p for p in experiments() if p["id"] == f"test.{sensor}")
    if plan["id"] != f"test.{sensor}":
        raise ValueError("unexpected experiment for this channel")
    source = "archive" if archive else sensor
    proof = _sample(root, sensor, source, TARGET["conditions"], suffix)
    result = "on" if proof["stance"] == "supports" else "off"
    trial = dict(kind="attempt", id=f"trial.{sensor}{suffix}", experiment=plan["id"],
                 text="Измерение сигнала", hypotheses=plan["hypotheses"], seconds=1, cost=1,
                 source=source, status="observed", result=result, outcome=result,
                 retry_when="Новая серия", evidence_id=proof["id"], **TARGET)
    return [proof, trial]


def calibration(root):
    # В другой среде сигнал отсутствует. Это самостоятельный факт, а не ещё одна попытка.
    return [*measure(root, "south", archive=True), _sample(root, "south", "stage", "stage", ".stage")]


def dispute(root):
    # При калибровке второй канал записали под той же подписью, но не внесли в карту.
    plans = {p["id"]: p for p in experiments()}
    control = dict(plans["test.west"], id="control", text=plans["test.south"]["text"])
    proof, trial = measure(root, "west", suffix=".control")
    trial["experiment"] = control["id"]
    return [control, proof, trial, _sample(root, "west", "stage", "stage", ".stage")]


def record(store: Store, uid, revision, entries, *, release=False):
    return store.checkpoint_task(uid, "Проверить вывод", "Проба выполнена", entries=entries,
                                 expected_revision=revision, release=release)["revision"]


def independent_reader(root: Path, uid, revision):
    """Другой процесс с отдельной арендой. Не получает из совета ни команд, ни результата."""
    completed = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-m", "examples.planning_session",
         "read-west", str(root), uid, str(revision)],
        capture_output=True, check=True, timeout=30)
    return json.loads(completed.stdout)


def request_west(store, uid, options):
    advice = store.recommend(uid, **options, direct_confirmation=True)
    if advice["reason"] != "direct_observation_required" or advice["recommended"] != "test.west":
        raise RuntimeError(advice["reason"])
    return advice


def demo(root: Path):
    uid, prior, policy = prepare(root)
    store = journal(root)
    options = dict(objective="note_rank", policy=policy, **TARGET)
    before = store.recommend(uid, **options)
    calibration_rev = record(store, prior, 3, calibration(root))
    after = store.recommend(uid, **options)
    local = store.recommend(prior, objective="note_rank", **TARGET)
    record(store, prior, calibration_rev, dispute(root), release=True)
    disputed = store.recommend(uid, **options)
    south = next(row for row in disputed["ranked"] if row["id"] == "test.south")
    revision = record(store, uid, 3, measure(root, "north") + measure(root, "south"))
    normal = store.recommend(uid, **TARGET)
    advice = request_west(store, uid, options)
    try:
        store.finish_task(uid, "Готово", conclusions=["west"], expected_revision=revision, **TARGET)
    except ConflictError:
        if store.get_task(uid)["revision"] != revision:
            raise RuntimeError("rejected completion wrote an event")
    else:
        raise RuntimeError("missing proof accepted")
    released = store.checkpoint_task(uid, "Снять показания", "Требуется наблюдение",
                                     expected_revision=revision)
    measured = independent_reader(root, uid, released["revision"])
    reader = journal(root, "technician")
    checked = reader.recommend(uid, **options, direct_confirmation=True)
    if checked["reason"] != "already_confirmed":
        raise RuntimeError(checked["reason"])
    closed = reader.finish_task(uid, "Сигнал обнаружен", conclusions=["west"],
                                expected_revision=measured["revision"], **TARGET)
    return dict(empty=before["recommended"], with_history=after["recommended"],
                estimate=after["ranked"][0]["estimate"], calibration_review=local["reason"],
                with_dispute=disputed["recommended"], disputed_estimate=south["estimate"],
                observations={row["experiment"]: row["reason"] for row in disputed["observations"]},
                current_unchanged=after["head"] == before["head"], baseline=normal["recommended"],
                remaining=advice["remaining_hypotheses"], requested=advice["recommended"],
                reason=advice["reason"], verified=advice["verified"], premature_finish="blocked",
                measured=measured, proof=checked["confirmed_by"], completion=closed["completion"],
                audit=reader.audit())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("demo")
    setup = commands.add_parser("prepare")
    setup.add_argument("root", type=Path)
    setup.add_argument("--dispute", action="store_true", help="добавить спорный замер вне карты")
    reader = commands.add_parser("read-west")
    reader.add_argument("root", type=Path)
    reader.add_argument("task_id")
    reader.add_argument("revision", type=int)
    args = parser.parse_args()
    if args.action == "demo":
        with tempfile.TemporaryDirectory() as work:
            result = demo(Path(work) / "lab")
    elif args.action == "prepare":
        uid, prior, _ = prepare(args.root)
        store = journal(args.root)
        entries = calibration(args.root)
        if args.dispute:
            entries.extend(dispute(args.root))
        record(store, prior, 3, entries, release=True)
        result = dict(task_id=uid, prior=prior, directory=str(args.root.resolve()))
    else:
        store = journal(args.root, "technician")
        lease = store.claim_task(args.task_id, expected_revision=args.revision)
        # После передачи аренды получаем новый ответ. Карта не задаёт путь и не подменяет замер.
        policy = json.loads((args.root / "policy.json").read_bytes())
        advice = request_west(store, args.task_id, dict(objective="note_rank", policy=policy, **TARGET))
        entries = measure(args.root, "west", plan=advice["ranked"][0])
        revision = record(store, args.task_id, lease["revision"], entries)
        result = dict(revision=revision, outcome=entries[-1]["outcome"])
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
