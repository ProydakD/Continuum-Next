"""Явная регистрация проверенной проекции JS → OpenAPI. Не исполняет код клиента."""
from __future__ import annotations

import subprocess
from pathlib import Path

from .dependencies import digest, propose
from .ledger import Ledger, canonical, identifier, require_text
from .store import ConflictError, Store
from .watch import Watch, _git

MANIFEST = "continuum.contracts.json"
# В requires клиента входят schema и по одному основанию на каждый другой модуль.
_MAX_GROUP_MODULES = 16


def _checkout(root: Path) -> dict:
    commit = None
    if any((directory / ".git").exists() for directory in (root, *root.parents)):
        try:
            commit = _git(root, "rev-parse", "--verify", "HEAD")
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise ConflictError("unresolved Git HEAD; retry after checking the project") from exc
    return dict(checkout=digest(str(root)), head=commit)


def preview(root: Path, targets: list[dict], *, contract: str = "openapi.json", workspace: str = "lab",
            version: str = "v1", conditions: str = "local") -> dict:
    """Оператор задаёт точки входа и вопрос, но не пути к полям. Журнал не открывается."""
    root = root.resolve(strict=True)
    if not isinstance(targets, list) or not 1 <= len(targets) <= 64:
        raise ValueError("expected 1..64 entry points")
    workspace = require_text(workspace, "workspace", 128)
    snapshot = _checkout(root)
    groups, sources, files = {}, {}, {}
    for target in targets:
        if not isinstance(target, dict):
            raise ValueError("expected an entry point")
        name = identifier(target.get("id"))
        if name in groups:
            raise ValueError("duplicate entry point id")
        analysis = propose(root, target, version=version, conditions=conditions)
        groups[name] = group = {"analysis": analysis, "module": target["module"]}
        projection = analysis["projection"]
        if not projection:
            continue
        # accept повторяет этот же просмотр до открытия профиля и БД.
        modules = projection["files"]
        missing_entry = group["module"] not in modules
        if missing_entry or len(modules) > _MAX_GROUP_MODULES:
            reason = "entry_module_missing" if missing_entry else "module_limit_exceeded"
            group["issue"] = dict(reason=reason, group=name, modules=len(modules), limit=_MAX_GROUP_MODULES)
            continue
        if analysis.get("requires_resolution_check"):
            continue
        fragment = dict(operation=projection["operation"], property=projection["property"],
                        assertion="nonnegative_integer")
        source = f"{contract}#{digest(fragment)}"
        group["source"] = source
        sources[source] = dict(kind="openapi", source=source, path=contract, conditions=conditions, **fragment)
        for path, sha in modules.items():
            if files.setdefault(path, sha) != sha or path == source:
                raise ConflictError("input changed while analysing modules")
    if files.keys() & sources.keys():
        raise ValueError("ambiguous contract and client labels")
    for path in sorted(files):
        sources[path] = dict(kind="file", path=path, source=path, conditions=conditions)
    manifest = dict(workspace=workspace, sources=list(sources.values()))
    if len(canonical(manifest).encode()) >= 65536:
        raise ValueError("split targets into groups with profiles up to 64 KiB including LF")
    signals = Watch.preview(root, manifest).observe() if sources else []
    for signal in signals:
        if signal["kind"] == "file" and signal.get("observed", {}).get("sha256") != files[signal["source"]]:
            raise ConflictError("module changed after parsing; preview again")
    ready = all("source" in group for group in groups.values()) and all(s["state"] == "measured" for s in signals)
    if _checkout(root) != snapshot:
        raise ConflictError("Git HEAD changed during preview")
    report = dict(schema="continuum.contracts/1", **snapshot, manifest=manifest, groups=groups,
                  version=version, conditions=conditions, signals=signals, ready=ready)
    return {**report, "digest": digest(report)}


def _register(store, conn, report, name, group):
    ws = report["manifest"]["workspace"]
    request = "contract:" + digest([report["digest"], name])
    previous = conn.execute("SELECT * FROM events WHERE workspace=? AND request_key=?", (ws, request)).fetchone()
    projection = group["analysis"]["projection"]
    entry = group["module"]
    # Все модули цепочки — обязательные предпосылки, не взаимозаменяемые свидетельства.
    modules = sorted(path for path in projection["files"] if path != entry)
    sources = {"schema": group["source"], **{f"module.{i}": path for i, path in enumerate(modules)}}
    policy = store._delivery_policy(["client"])
    policy["sources"] = {**sources, "client": entry}
    policy["projection_algorithm"] = group["analysis"]["algorithm"]
    # Новая сумма файла не доказывает, что в нём осталась та же проекция.
    # Для новой реализации нужно повторить разбор и явно принять новую группу.
    policy["projection"] = {key: projection["files"][source]
                            for key, source in policy["sources"].items() if key != "schema"}
    title = require_text(f"{name}: {entry}", "title", 250)
    body = dict(title=title, objective="Check the required nonnegative integer projection",
                next_step="Review the proposed dependencies", version=report["version"], delivery=policy)
    if previous:
        event = store._decode(previous)
        if event["action"] != "created" or event["payload"] != body:
            raise ConflictError("entry point request key already in use")
        task, _ = store._read(conn, event["task_id"], ws)
        return task["id"]
    ledger = Ledger()
    task = store._append(conn, {}, ledger, ws, "created", body, request)
    store._append(conn, task, ledger, ws, "claimed", {"seconds": 600})
    measured = {s["source"]: s["observed"] for s in report["signals"]}
    entries = []
    for key, source in policy["sources"].items():
        if key == "schema":
            text = f"{projection['operation']} {canonical(projection['property'])}: required nonnegative integer"
        elif key == "client":
            text = f"{entry} projects a required nonnegative integer under the contract"
        else:
            text = f"Projection uses module {source}"
        entries.extend([
            dict(kind="claim", id=key, text=text, requires=list(sources) if key == "client" else []),
            dict(kind="evidence", id="obs." + key, claim=key, source=source, stance="supports",
                 text="Reviewed input " + group["analysis"]["digest"], conditions=report["conditions"],
                 project_version=report["version"], **measured[source]),
        ])
    store._append(conn, task, ledger, ws, "checkpointed", dict(
        entries=entries, release=True, next_step="Check current sources before closing", result="Projection recorded"))
    store._guard_conclusions(task, ledger, report["signals"], strict=True, accepted=["client"],
                             version=report["version"], conditions=report["conditions"])
    return task["id"]


def accept(root: Path, targets: list[dict], *, db_path: Path, digest: str, actor: str = "reviewer",
           contract: str = "openapi.json", workspace: str = "lab", version: str = "v1",
           conditions: str = "local") -> dict:
    """Принимает просмотренную группу целиком. Существующий профиль не перезаписывается."""
    root = root.resolve(strict=True)
    report = preview(root, targets, contract=contract, workspace=workspace, version=version, conditions=conditions)
    if report["digest"] != digest or not report["ready"]:
        issues = [group["issue"] for group in report["groups"].values() if "issue" in group]
        detail = ": " + canonical(issues) if issues else ""
        raise ConflictError("contract preview changed or incomplete; review again" + detail)
    path = root / MANIFEST
    if path.is_symlink() or path.resolve().parent != root:
        raise ValueError("expected a local manifest")
    try:
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(canonical(report["manifest"]) + "\n")
    except FileExistsError:
        if not path.is_file() or path.stat().st_size > 65536 or path.read_bytes() != (
                canonical(report["manifest"]) + "\n").encode():
            raise ConflictError("existing profile differs; preserve it and use a separate checkout") from None
    store = Store(db_path, actor=actor, watch=path, strict=True)
    store._validate_workspace(workspace)
    with store._tx(write=True) as conn:
        def check():
            store.watch.check_profile()
            if (store.watch.sources != report["manifest"]["sources"] or store._observe() != report["signals"]
                    or _checkout(root) != {"checkout": report["checkout"], "head": report["head"]}):
                raise ConflictError("contract snapshot changed; preview again")

        check()
        tasks = {name: _register(store, conn, report, name, group) for name, group in report["groups"].items()}
        check()
    return dict(tasks=tasks, digest=digest, watch=MANIFEST)
