"""Воспроизводимые трассы M. Временный каталог живёт только до возврата результата."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter_ns

from continuum_next import ConflictError, Store, __version__

from .adapter import (ENVIRONMENT, VERSION, Graph, _focus, _proof, _publish, _write_task,
                      append_pair, check_receipt, encode, read_changes, read_pairs, receipt, require)


def _size(value):
    return len(encode(value).encode())


def _timed(call, *args, **kwargs):
    start = perf_counter_ns()
    result = call(*args, **kwargs)
    return result, (perf_counter_ns() - start) // 1000


def _restart(root):
    code = ("import sys; from experiments.continuum3_v3.m.adapter import Graph,encode; "
            "print(encode(Graph(sys.argv[1]).snapshot()))")
    return json.loads(subprocess.check_output([sys.executable, "-B", "-X", "utf8", "-c", code, str(root)],
                                              cwd=Path(__file__).resolve().parents[3]))


def _check(snapshot, allowed):
    nodes = snapshot["nodes"]
    require(_size(snapshot) <= 8192, "oversize snapshot")
    for key, row in nodes.items():
        require(row["action"] == ("use" if key in allowed else "recheck") and
                (row["value"] is not None) == (key in allowed), f"unexpected {key} in {allowed}: {row}")
    return snapshot


def _same(before, after, unchanged):
    for key in before["nodes"]:
        match = before["nodes"][key]["ref"] == after["nodes"][key]["ref"]
        require(match == (key in unchanged), "wrong set of changed addresses: " + key)


def _main(root):
    graph = Graph(root / "live")
    steps = []
    events = []

    def step(name, allowed, operation=None, **scope):
        result, write_us = _timed(operation) if operation else (None, 0)
        snapshot, lookup_us = _timed(graph.snapshot, **scope)
        _check(snapshot, allowed)
        changes = read_changes(graph.open(), after_seq=events[-1]["seq"] if events else 0)
        events.extend(changes)
        evidence = [entry["id"] for e in changes for entry in e["payload"].get("entries", [])
                    if entry["kind"] == "evidence"]
        item = dict(name=name, snapshot=snapshot, seq=events[-1]["seq"], new_events=len(changes),
                    measurements=[k for k in evidence if k.startswith("read.")],
                    copies=[k for k in evidence if k.startswith("copy.")],
                    unavailable=sorted(set(snapshot["nodes"]) - set(allowed)),
                    cost=dict(operation_us=write_us, lookup_us=lookup_us, snapshot_bytes=_size(snapshot),
                              new_event_bytes=sum(_size(e) for e in changes)))
        if result and "affected_tasks" in result:
            item["impact"] = {k: result[k] for k in ("digest", "status", "affected_tasks")}
        steps.append(item)
        return snapshot

    initial = step("seed", "ABCD", graph.seed)
    restarted, restart_us = _timed(_restart, graph.root)
    require(initial == restarted, "cross-process read drift")
    transferred = step("project-only", "ABCD", project_version="p2")
    require(transferred["nodes"] == initial["nodes"] and not graph.fresh(initial, project_version="p2"),
            "project version changed, repeat binding")
    step("wrong-environment", "", environment="staging")
    step("small-budget", "ABD", max_bytes=2048)
    saved, backup_us = _timed(graph.backup, root / "backup")
    boundary = list(events)
    neighbor = step("neighbor", "ABCD", lambda: graph.change("N", {"note": "new"}))
    require(graph.fresh(initial) and initial["nodes"] == neighbor["nodes"], "unrelated source invalidated C")

    # Новое чтение перед действием успешно, но правка до приёмки уже видна
    # через watch, без scan и без изменения якоря журнала.
    before_action = graph.fresh(neighbor)
    pending = step("A-pending", "BD", lambda: graph.change("A", {"format": "str"}, confirm=False))
    before_accept = graph.fresh(neighbor)
    require(before_action and not before_accept and pending["anchor"] == neighbor["anchor"], "stale acceptance")
    step("A-reviewed", "BD", lambda: graph.review("A"))
    step("A-repeat", "BD")
    step("A-partial", "ABD", lambda: graph.recover(compose=False))
    after_a = step("A-recovered", "ABCD", graph.recover)
    _same(initial, after_a, "BD")
    require(not graph.fresh(initial), "old A references became usable")
    step("B-reviewed", "AD", lambda: graph.change("B", {"divisor": 4}))
    after_b = step("B-recovered", "ABCD", graph.recover)
    _same(after_a, after_b, "AD")

    # Результат и сама формула совпали, байты источника и ссылки — нет.
    step("same-value-edited", "AD", lambda: graph.change("B", {"divisor": 4}))
    same = step("same-value-recovered", "ABCD", graph.recover)
    _same(after_b, same, "AD")
    require(all(row["value"] == same["nodes"][k]["value"] for k, row in after_b["nodes"].items())
            and after_b["nodes"]["B"]["scope"] != same["nodes"]["B"]["scope"]
            and not graph.fresh(after_b), "same result masked a new source")
    rebuilt = step("reindexed", "ABCD", graph.open().rebuild_index)
    require(rebuilt == same and graph.open().audit(diagnostics=True)["index_ready"], "index drift")

    graph.new_checkout("other")
    copied = step("other-checkout", "ABCD", checkout="other")
    require(copied["nodes"] == same["nodes"] and not graph.fresh(same, checkout="other"), "checkout binding drift")
    step("local-review", "BD", lambda: graph.change("A", {"format": "int"}, checkout="other"), checkout="other")
    # Вернули ровно прежние байты: сохраняется эффект зарегистрированного
    # локального отзыва, в отличие от простого различия файлов.
    (graph.folder("other") / "A.json").write_bytes((graph.folder("main") / "A.json").read_bytes())
    step("local-restored-bytes", "BD", checkout="other")
    step("other-does-not-retire-main", "ABCD")
    final = receipt(graph.open())
    require(final["events"] == events, "step cursor mismatch")
    restored, restore_us = _timed(_restart, saved.root)
    require(restored == initial and receipt(saved.open())["events"] == boundary, "backup does not restore prefix")
    require(check_receipt(receipt(graph.open(), boundary), boundary, anchor=final["audit"]["anchor"]) == events,
            "prefix cannot resume")
    return dict(steps=steps, receipt=final, restored_anchor=restored["anchor"], restart_us=restart_us,
                backup_us=backup_us, restore_us=restore_us, before_action=before_action, before_accept=before_accept)


def _observed(graph, key, source, evidence_id, stance="supports"):
    raw = (graph.folder("main") / (source + ".json")).read_bytes()
    return _proof(key, evidence_id, source, sha256(raw).hexdigest(), raw.decode(), stance)


def _conflict(graph):
    """Изменение только исходной задачи не переписывает выпущенное правило."""
    initial = graph.snapshot()
    store = graph.open(actor="review")
    ref = initial["nodes"]["A"]["ref"]
    key = ref["task_id"]
    opened = store.reopen_task(key, "Противоречие", "Проверка", expected_revision=ref["revision"])
    claimed = store.claim_task(key, expected_revision=opened["revision"])
    disputed = store.checkpoint_task(key, "Новый замер", "Есть встречный замер", release=False,
                                     expected_revision=claimed["revision"], entries=[
                                         _observed(graph, "A", "counter", "opposite", "contradicts"),
                                         _observed(graph, "A", "mirror", "additional")])
    contested = _check(graph.snapshot(), "BD")
    require(contested["nodes"]["A"]["rule_action"] == "use" and
            contested["nodes"]["A"]["origin_action"] == "recheck" and
            "contested" in contested["nodes"]["A"]["reasons"], "unobserved contradiction")
    before = store.audit()
    try:
        store.finish_task(key, "Оспорено", expected_revision=disputed["revision"], conclusions=["A"])
    except ConflictError:
        require(store.audit(anchor=before["anchor"]) == before, "partial conflicting write")
    else:
        raise ValueError("contested claim accepted")
    renewed = store.finish_task(key, "Проверено", expected_revision=disputed["revision"], conclusions=["A"], entries=[
        dict(kind="withdraw", target="opposite", reason="Сверка с основным источником"),
        dict(kind="withdraw", target="read.A", reason="Заменён новым измерением"),
        _observed(graph, "A", "A", "renewed.A")])
    _publish(store, "A", renewed, "renewed.A")
    stale_copy = _check(graph.snapshot(), "ABD")
    require(stale_copy["nodes"]["C"]["reasons"] == ["stale_link:A"], "outdated C link accepted")
    graph.recover()
    restored = _check(graph.snapshot(), "ABCD")
    _same(initial, restored, "BD")
    return dict(contested=contested, stale_copy=stale_copy, restored=restored, refused_anchor=before["anchor"],
                receipt=receipt(store))


def _alternative(graph):
    """Во второй композиции A имеет два самостоятельных подтверждения, B всё ещё обязателен."""
    store = graph.open(actor="second")
    entries = []
    for key, source in (("A", "A"), ("B", "B"), ("parallel", "C")):
        obs = _observed(graph, key, source, "read." + key)
        entries.extend([dict(kind="claim", id=key, text=encode(json.loads(obs["text"])["value"]),
                             requires=["A", "B"] if key == "parallel" else []), obs])
    entries.append(_observed(graph, "A", "mirror", "independent"))
    task = _write_task(store, "parallel", entries, ["parallel"], VERSION, ENVIRONMENT)
    rule = _publish(store, "parallel", task, "read.parallel")
    records = []
    for removed, expected, sources in ((None, "use", ["A", "mirror"]), ("A", "use", ["mirror"]),
                                       ("mirror", "recheck", [])):
        if removed:
            path = graph.folder("main") / (removed + ".json")
            path.rename(path.with_suffix(".missing"))
        row, = store.project_rules(key="parallel", version=VERSION, conditions=ENVIRONMENT)["rules"]
        require(row["usable"] == (expected == "use"), "alternative publication drift")
        for task_id, target, parent in ((task["id"], "parallel", "A"), (rule["id"], "rule", "dep.1")):
            card = _focus(store, task_id, VERSION, ENVIRONMENT, 65536)
            claims = {r["id"]: r for r in card["claims"]}
            active = sorted(e["source"] for e in claims[parent]["evidence"] if e["active"])
            require(claims[target]["action"] == expected and active == sources, "incorrect alternative evidence")
            records.append(dict(removed=removed, task_id=task_id, target=target,
                                action=claims[target]["action"], active=active))
    return dict(steps=records, receipt=receipt(store))


def _history(root):
    store = Store(root / "history.sqlite3", strict=True, actor="author")
    scope = dict(project="short", source="quantity", version="measurement-v1", environment="bench")
    refs, pairs = [], []
    for i in range(26):
        pair = dict(scope=scope, rows=[dict(id=f"pair-{i}-{n}", x=dict(q=n, z=0), y=n * (1 + i % 2))
                                      for n in (0, 1)])
        pairs.append(pair)
        refs.append(append_pair(store, pair))
    reader = Store(store.path, strict=True, actor="reader", create=False)
    through = refs[2]["seq"]
    shown = read_pairs(reader, [refs[0], refs[2]], through_seq=through)
    require(shown == [pairs[0], pairs[2]], "hidden history included")
    try:
        read_pairs(reader, [refs[0], refs[3]], through_seq=through)
    except ValueError as exc:
        require(str(exc) == "duplicate or future pair", "wrong reason for future rejection")
    else:
        raise ValueError("future pair accepted")
    full, pagination_us = _timed(receipt, reader)
    first = reader.changes(limit=100)
    tail = read_changes(reader, first["next_seq"])
    require(first["has_more"] and len(tail) == 4 and first["events"] + tail == full["events"]
            and read_changes(reader, limit=7) == full["events"], "events after 100 lost")
    return dict(visible=shown, through_seq=through, first_next_seq=first["next_seq"],
                tail_sequences=[r["seq"] for r in tail], receipt=full, pagination_us=pagination_us)


def run():
    require(__version__ == "2.3.1", "requires Continuum Next 2.3.1")
    with tempfile.TemporaryDirectory(prefix="continuum-m-") as directory:
        root = Path(directory)
        main = _main(root)
        baseline = Graph(root / "backup")
        return dict(schema="continuum.transfer/3.M", core=__version__, python=sys.version.split()[0],
                    main=main, conflict=_conflict(baseline.backup(root / "dispute")),
                    alternative=_alternative(baseline.backup(root / "alternative")), history=_history(root))
