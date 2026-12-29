"""Воспроизводимая проверка stdio. Только синтетическая папка, только временные профили."""
import argparse
from contextlib import contextmanager
import hashlib
from importlib.metadata import distribution, version
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dmemory

COMMIT = "61f13c2b3430949ed0e5b94a2bad0f78268cba32"
CONDITION = "local / ordinary"
OLD = "Старая отметка: синяя"
OLD_EVIDENCE = "Прочитано поле цвета: blue"
TITLE = "Не показывать заголовок при поиске"
NEW = "Новая отметка: зелёная"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest(root, glob="*"):
    return {p.relative_to(root).as_posix(): digest(p) for p in sorted(root.rglob(glob)) if p.is_file()}


def checksum(obj):
    raw = json.dumps(obj, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def package_check(base):
    head = subprocess.check_output(["git", "-C", base, "rev-parse", "HEAD"], text=True).strip()
    changes = subprocess.check_output(["git", "-C", base, "status", "--porcelain", "--", "continuum_next"])
    assert head == COMMIT and not changes
    package = distribution("continuum-next")
    actual = manifest(Path(package.locate_file("continuum_next")), "*.py")
    assert actual and actual == manifest(base / "continuum_next", "*.py")
    assert (package.version, version("mcp")) == ("2.7.4", "2.3.0")
    return {"git_head": head, "continuum_next": package.version, "mcp": version("mcp"),
            "python": sys.version.split()[0], "matched_python_files": len(actual),
            "package_manifest_sha256": checksum(actual)}


def claim(reply, task_id, action, *, text=None):
    context = reply.get("current", reply)
    assert context["for_use"] is True
    task, = [item for item in context["matches"] if item["task_id"] == task_id]
    row, = task["claims"]
    assert row["action"] == action and row["usable"] == (action == "use")
    if text:
        assert row["text"] == text
    if action != "use":
        assert "text" not in row and all("text" not in b for b in row["evidence"])
        markers = ("Без наблюдения", "не проверено") if row["state"] == "proposed" else (OLD, OLD_EVIDENCE, TITLE)
        assert all(fragment not in str(reply) for fragment in markers)
    return row


def exercise(root, raw, stats):
    source_dir = root / "visible"
    source_dir.mkdir()
    source = source_dir / "sample.json"
    source.write_bytes(b'{"color":"blue"}\n')
    marker = source_dir / "release.txt"
    marker.write_bytes(b"one\n")
    first = checksum(manifest(source_dir))
    source_v1 = digest(source)
    master = root / "master"
    entries = []
    homes, identities, interfaces = set(), set(), set()

    class Recorded(dmemory.Memory):
        # Аудит настоящего транспорта, включая initialize, список схем и проверку привязки.
        def _exchange(self, request):
            try:
                result = super()._exchange(request)
            except json.JSONDecodeError as err:
                if not err.doc:
                    event = {"session": self.trace_id, "request": request, "transport": "EOF"}
                    raw.write(json.dumps(event, ensure_ascii=False) + "\n")
                    raw.flush()
                raise
            event = {"session": self.trace_id, "request": request, "response": result}
            raw.write(json.dumps(event, ensure_ascii=False) + "\n")
            raw.flush()
            return result

    @contextmanager
    def session(arm, profile):
        current = checksum(manifest(source_dir))
        bridge = Recorded(arm, directory=source_dir, profile=profile, version=current, python=Path(sys.executable),
                          weights=root / "unused_weights", template=root / "unused_template")
        bridge.trace_id = profile.name
        start = time.monotonic()
        with bridge as m:
            ready = time.monotonic() - start
            home = Path(m._temp.name)
            assert home.is_dir() and not home.is_relative_to(profile) and home not in homes
            homes.add(home)
            project = m.call("continuum_project", {})
            assert project["kind"] == "folder" and not project["watch"] and not project["archive_wings"]
            assert "root_name" not in project and str(root) not in str(project)
            identities.add((project["project_id"], project["checkout_id"], project["workspace"]))
            interfaces.add(checksum([m.tools, m.hint]))
            for tool in m.tools:
                assert tool["type"] == "function" and tool["inputSchema"]["type"] == "object"
                assert "oneOf" not in tool["inputSchema"]
            yield m
        assert m._proc.poll() == 0 and not home.exists()
        entries.append({"arm": arm, "initialized": project["initialized"], "version": current,
                        "rpc_requests": m._seq, "startup_seconds": round(ready, 3),
                        "total_seconds": round(time.monotonic() - start, 3), "returncode": m._proc.returncode})

    def recall(m, conditions=CONDITION):
        return m.call("continuum_recall", {"query": source.name, "version": m.version,
                                           "conditions": conditions, "require_match": True})

    def context(m, task_id):
        return m.call("continuum_context", {"task_id": task_id, "version": m.version,
                                            "conditions": CONDITION, "for_use": True})

    def invoke(m, name, **args):
        return m.call("continuum_task", {"operation": "continuum_" + name, "arguments": args})

    def transfer(original, name):
        copy = shutil.copytree(original, root / name)
        assert manifest(original) == manifest(copy)
        return copy

    with session("D", master) as m:
        assert recall(m)["current"]["matches"] == []
        assert m.version == first and first != source_v1
        note = {"title": TITLE, "text": OLD, "source": source.name, "observation": OLD_EVIDENCE,
                "version": source_v1, "conditions": CONDITION, "project_version": first}
        saved = m.call("continuum_remember", note)
        assert saved["created"] and saved["recorded_state"] == "supported"
        assert not m.call("continuum_remember", note)["created"]
        old_id = saved["task_id"]
        use = claim(recall(m), old_id, "use", text=OLD)
        assert use["evidence"][0]["text"] == OLD_EVIDENCE
        assert "conditions_different" in claim(recall(m, "other"), old_id, "recheck")["reasons"]
        proposal = m.call("continuum_remember", {"title": "Без наблюдения", "text": "не проверено"})
        assert proposal["recorded_state"] == "proposed"
        claim(context(m, proposal["task_id"]), proposal["task_id"], "recheck")
        for operation in ("continuum_create_task", "continuum_claim_task", "continuum_checkpoint_task",
                          "continuum_verify_source", "continuum_reopen_task", "continuum_finish_task"):
            schema = m.call("continuum_task", {"operation": operation})["inputSchema"]
            assert schema["type"] == "object" and schema == m._schemas[operation]
        task = invoke(m, "create_task", title="Обычный журнал", objective="Открыть", next_step="Замер",
                      version=first)["task"]
        lease = invoke(m, "claim_task", task_id=task["id"], expected_revision=task["revision"])["task"]
        conflict = invoke(m, "claim_task", task_id=task["id"], expected_revision=task["revision"])
        assert "error" in conflict
        renewed = invoke(m, "renew_lease", task_id=task["id"], expected_revision=lease["revision"])["task"]
        logged = invoke(m, "checkpoint_task", task_id=task["id"], expected_revision=renewed["revision"],
                        result="Замер завершён", next_step="Закрыть", release=False)["task"]
        closed = invoke(m, "finish_task", task_id=task["id"], expected_revision=logged["revision"],
                        result="Завершено", conclusions=[])["task"]
        assert closed["status"] == "done" and closed["revision"] == task["revision"] + 4
        stats["normal_task_revisions"] = [t["revision"] for t in (task, lease, renewed, logged, closed)]
        stats["proposal"] = proposal["recorded_state"]
        stats["old_source_sha256"] = source_v1
        stats["checked_retries"] = ["deduplicated_note", "stale_claim_revision_rejected"]

    before = manifest(master)
    assert before and all(name.startswith("continuum/projects/") for name in before)
    ten = transfer(master, "ten")
    with session("D10", ten) as m:
        same = claim(recall(m), old_id, "use", text=OLD)
        assert use == same == claim(context(m, old_id), old_id, "use", text=OLD)
        assert m.call("continuum_remember", {"title": "Отдельная копия", "text": "не переносить"})["created"]
    assert before == manifest(master) and before != manifest(ten)

    for arm, name in (("D0", "empty1"), ("D0", "empty2"), ("D10", "replay")):
        with session(arm, root / name) as m:
            current = recall(m)["current"]
            assert not current["matches"] and not current["cursor"] and current["match_status"] == "insufficient"
            if name == "empty1":
                assert m.call("continuum_remember", {"title": source.name, "text": "проба"})["created"]
    try:
        with session("D0", root / "empty1"):
            raise AssertionError("nonempty zero control")
    except RuntimeError as err:
        assert "empty profile" in str(err)

    marker.write_bytes(b"two\n")
    with session("D", transfer(master, "revision")) as m:
        assert m.version != first and digest(source) == source_v1
        changed = claim(recall(m), old_id, "recheck")
        assert "version_different" in changed["reasons"]
        claim(context(m, old_id), old_id, "recheck")
        stats["project_version_only"] = {"action": changed["action"], "reasons": changed["reasons"]}
        for name, args in (
            ("continuum_context", dict(task_id=old_id, version=m.version, conditions=CONDITION, for_use=False)),
            ("continuum_recall", dict(query=source.name, version=first, conditions=CONDITION, require_match=True)),
            ("continuum_handoff", dict(task_id=old_id)),
            ("continuum_task", dict(operation="continuum_handoff", arguments={"task_id": old_id})),
            ("continuum_remember", note),
            ("continuum_recall", dict(query=source.name, version=m.version, conditions=CONDITION,
                                      require_match=True, limit=900)),
            ("continuum_recall", dict(query=source.name, version=m.version, conditions=CONDITION,
                                      require_match=True, limit="database history")),
        ):
            rejected = m.call(name, args)
            assert set(rejected) == {"error"} and str(root) not in str(rejected)
    marker.write_bytes(b"one\n")

    # Меняем реальный файл уже внутри сессии, не выдавая это за автоматическое обнаружение.
    revised = transfer(master, "review")
    with session("D", revised) as m:
        assert m.version == first
        source.write_bytes(b'{"color":"green"}\n')
        source_v2 = digest(source)
        assert source_v2 != source_v1
        before_check = claim(recall(m), old_id, "use", text=OLD)
        opened = invoke(m, "reopen_task", task_id=old_id, expected_revision=saved["revision"],
                        reason="Замер изменился", next_step="Сверить")
        assert TITLE not in str(opened)
        lease = invoke(m, "claim_task", task_id=old_id, expected_revision=opened["task"]["revision"])
        assert TITLE not in str(lease)
        verified = invoke(m, "verify_source", task_id=old_id, expected_revision=lease["task"]["revision"],
                          target="basis", conditions=CONDITION, reason="Повторно измерено", version=source_v2)
        assert verified["applicability"] == "stale"
        stale = claim(recall(m), old_id, "recheck")
        assert stale["state"] == "stale"
        withdrawn = invoke(m, "checkpoint_task", task_id=old_id, expected_revision=verified["task"]["revision"],
                           result="Отозвано", next_step="Новая запись", entries=[
                               {"kind": "withdraw", "target": "note", "reason": "Основание изменилось"}])
        assert withdrawn["task"]["status"] == "open" and TITLE not in str(withdrawn)
        removed = claim(context(m, old_id), old_id, "exclude")
        assert removed["state"] == "withdrawn"
        stats["changed_source"] = {"new_source_sha256": source_v2, "without_watch": before_check["action"],
                                   "after_explicit_verification": stale["action"], "state": stale["state"],
                                   "after_withdrawal": removed["action"]}
    with session("D", transfer(revised, "correction")) as m:
        assert m.version != first and digest(source) == source_v2
        claim(recall(m), old_id, "exclude")
        new = m.call("continuum_remember", {**note, "title": "Поправка", "text": NEW,
                     "observation": "Прочитано поле цвета: green", "sha256": source_v2,
                     "version": source_v2, "project_version": m.version})
        assert new["created"] and new["task_id"] != old_id
    restart = transfer(root / "correction", "restart")
    with session("D10", restart) as m:
        result = recall(m)
        claim(result, old_id, "exclude")
        claim(result, new["task_id"], "use", text=NEW)
        stats["correction_after_restart"] = ["exclude", "use"]

    assert before == manifest(master) and len(identities) == len(interfaces) == 1
    assert len(entries) == len(homes)
    stats["sessions"] = entries
    stats["interface_sha256"] = interfaces.pop()
    stats["distinct_project_checkout_workspace_tuples"] = len(identities)
    stats["distinct_ephemeral_homes_removed"] = len(homes)
    stats["snapshot_preserved"] = True
    stats["cold_restart"] = {"D0": 2, "D10": 1, "warm_D0_rejected": True}
    # Некорректное хранилище не считаем пустой памятью. Меняется только искусственная тестовая копия.
    broken = transfer(master, "damaged")
    db, = broken.rglob("*.sqlite3")
    db.write_bytes(b"not an SQLite file")
    try:
        with session("D", broken) as m:
            recall(m)
        raise AssertionError("corrupt profile accepted")
    except RuntimeError as err:
        # При открытии существующей БД Store читает схему до запуска stdio.
        assert str(err) == "MCP transport failed" and isinstance(err.__cause__, json.JSONDecodeError)
        assert not err.__cause__.doc
    stats["corrupt_profile"] = "EOF before initialize reply; no fallback to empty history"
    # Новая физическая папка при том же абсолютном пути — уже другая привязка.
    assert source_dir.resolve().parent == root
    original = source_dir.rename(root / "original")
    shutil.copytree(original, source_dir)
    try:
        with session("D10", restart):
            raise AssertionError("replaced directory accepted")
    except RuntimeError as err:
        assert "profile does not belong" in str(err)
    stats["same_path_replaced_anchor_rejected"] = True


def main():
    if not __debug__:
        raise RuntimeError("run without -O")
    args = argparse.ArgumentParser()
    args.add_argument("--base", type=Path, required=True)
    args.add_argument("--work", type=Path, required=True)
    args.add_argument("--report", type=Path, required=True)
    cfg = args.parse_args()
    stats = {"versions": package_check(cfg.base.resolve()), "adapter_sha256": digest(Path(dmemory.__file__)),
             "test_sha256": digest(Path(__file__))}
    cfg.work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cfg.work.resolve()) as temp, tempfile.NamedTemporaryFile(
            mode="w", prefix="trace-", suffix=".jsonl", dir=cfg.work, encoding="utf-8", newline="\n", delete=False) as raw:
        exercise(Path(temp), raw, stats)
    stats["trace"] = {"file": Path(raw.name).name, "sha256": digest(Path(raw.name))}
    stats["result"] = "PASS"
    cfg.report.write_text(json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print("PASS:", len(stats["sessions"]), "sessions;", stats["changed_source"])


if __name__ == "__main__":
    main()
