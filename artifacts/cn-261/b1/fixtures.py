"""Данные B1: только временный профиль, локальные пакеты и синтетические значения."""
import hashlib
import importlib.metadata
import json
from pathlib import Path
import sys

import continuum_next
from continuum_next import Store
from continuum_next import contracts
from continuum_next.watch import Watch

PLAN = json.loads(Path(__file__).with_name("plan.json").read_text(encoding="utf-8"))
SCOPE = dict(version="r5", conditions="quay")
DB = "dock.sqlite3"


def version(required):
    v = importlib.metadata.version("continuum-next")
    file = Path(continuum_next.__file__).resolve()
    if not (v == continuum_next.__version__ == required and file.is_relative_to(Path(sys.prefix).resolve())):
        raise RuntimeError(f"Не установлен ожидаемый пакет {required}: {file} {v}")
    extras = {k: importlib.metadata.version(k) for k in (
        "mcp", "tree-sitter", "tree-sitter-javascript", "tree-sitter-typescript")}
    return dict(python=sys.version, package=v, file=str(file), extras=extras)


def write(path, body):
    if not isinstance(body, str):
        body = json.dumps(body, ensure_ascii=False, indent=2)
    path.write_text(body + "\n", encoding="utf-8", newline="\n")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def claim(name="rule1", text="Разрешена отгрузка", **kw):
    return dict(kind="claim", id=name, text=text, **kw)


def obs(source, name="stamp", claim="rule1", env="quay", stance="supports", **kw):
    if "sha256" not in kw:
        kw.setdefault("version", "sensor-8")
    return dict(kind="evidence", id=name, claim=claim, stance=stance, source=source,
                text="Измерено на стенде", conditions=env, **kw)


def withdraw(name):
    return dict(kind="withdraw", target=name, reason="Контрольный образец отозван")


def add(store, title, entries, version="r5", objective="Сверить", **kw):
    task = store.create_task(title, objective, "Повторить", version=version, **kw)
    return update(store, task["id"], entries)


def update(store, tid, entries):
    task = store.claim_task(tid, expected_revision=store.get_task(tid)["revision"])
    return store.checkpoint_task(tid, "Сверить", "Записано", entries=entries,
                                 expected_revision=task["revision"])


def schema(field, dialect="3.1.0"):
    result = dict(type="object", required=["palletCount"], properties={"palletCount": field})
    payload = {"description": "Успех", "content": {"application/json": {"schema": result}}}
    return dict(openapi=dialect, info=dict(title="Dock", version="R"),
                paths={"/dock": {"get": {"responses": {"200": payload}}}})


def fragment(test):
    return dict(kind="openapi", source="dock:" + test, assertion=test, path="openapi.json",
                operation=PLAN["F4"]["operation"], property=["palletCount"], conditions="quay")


def esm(root, count, entry="inbound", shared=0):
    # Две точки входа с одинаковым хвостом нумеруются от листа к корню.
    for n in range(1, count + 1):
        path = root / (entry + ".mjs" if n == count else f"deck{n}.mjs")
        if n <= shared:
            if not path.is_file():
                raise RuntimeError(path)
            continue
        write(path, "export function read(crate) { return crate.palletCount; }" if n == 1
              else "export { read } from './deck%d.mjs';" % (n - 1))
    return dict(id=entry, module=entry + ".mjs", export="read", argument=0, input=PLAN["F4"]["operation"])


def archived(root, replay):
    db = root / DB
    manifest = root / "continuum.contracts.json"
    if replay:
        info = json.loads((root / "expected.json").read_text(encoding="utf-8"))
    else:
        write(root / "openapi.json", schema(dict(type="integer", minimum=0)))
        entry = esm(root, 16)
        p = contracts.preview(root, [entry], **SCOPE)
        if not p["ready"]:
            raise RuntimeError(str(p["groups"])[:1000])
        saved = contracts.accept(root, [entry], db_path=db, digest=p["digest"], **SCOPE)
        info = dict(id=saved["tasks"]["inbound"], module="inbound.mjs")
    store = Store(db, watch=manifest, create=False, actor="pilot")
    tid = info["id"]
    if not replay:
        store.export_history(tid, root / "history.jsonl")
        info.update(audit=store.audit(), snapshot=store.handoff(tid, revision=3))
        write(root / "expected.json", info)
    else:
        store.audit(anchor=info["audit"]["anchor"])
        store.check_history(tid, root / "history.jsonl", revision=3)
        if store.handoff(tid, revision=3) != info["snapshot"]:
            raise RuntimeError("Старое чтение не восстановило снимок ревизии 3")
    return dict(audit=store.audit(), db=sha(db), manifest=sha(manifest))


def archived_watch(root):
    path = root / "openapi.json"
    manifest = root / "watch.json"
    write(manifest, dict(workspace="lab", sources=[fragment("nullable")]))
    watch = Watch(manifest)
    results = {}
    for case in ("gapEnum", "gap"):
        field = next(x[1] for x in PLAN["F4"]["cases"] if x[0] == case)
        write(path, schema(field))
        results[case] = watch.observe()[0]
    # Сохраняется источник ранее реально измеренной гарантии, а не недопустимой схемы.
    measured = results["gapEnum"]
    if measured["state"] != "measured":
        raise RuntimeError("Нет исходного наблюдения 2.6.0")
    store = Store(root / DB, actor="old-reader")
    t = add(store, "NullPolicy.allowEmpty",
            [claim(), obs(measured["source"], sha256=measured["observed"]["sha256"])])
    write(root / "expected.json", dict(id=t["id"], audit=store.audit(), signals=results))
    return dict(audit=store.audit(), db=sha(root / DB), manifest=sha(manifest))


if __name__ == "__main__":
    action, path = sys.argv[1:]
    root = Path(path)
    if action not in {"create", "replay"} or root.exists() != (action == "replay"):
        raise ValueError("Нужен новый каталог для создания и существующий для чтения")
    env = version("2.6.0")
    if action == "create":
        (root / "app").mkdir(parents=True)
        (root / "watch").mkdir()
        env["watch"] = archived_watch(root / "watch")
    env["app"] = archived(root / "app", action == "replay")
    print(json.dumps(env, ensure_ascii=False))
