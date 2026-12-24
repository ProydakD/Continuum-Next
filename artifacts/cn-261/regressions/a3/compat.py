"""Синтетический перенос сохранённой базы. Запускать из корня сначала 2.6.0, затем исправленной версии."""
import json
from hashlib import sha256
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path.cwd()))
from continuum_next import ConflictError, Store, openapi
from continuum_next.ledger import canonical
from continuum_next.watch import Watch

mode, path = sys.argv[1:]
base = Path(path)
base.mkdir(exist_ok=True)
original = base / "legacy"
scope = dict(version="v1", conditions="local")

def write(path, value):
    path.write_bytes(canonical(value).encode())

def contract(with_enum):
    leaf = dict(type=["integer", "null"], exclusiveMinimum=0, exclusiveMaximum=1)
    if with_enum:
        leaf.update(enum=[None, 0, 1])
    schema = dict(type="object", required=["seats"], properties=dict(seats=leaf))
    response = dict(description="OK", content={"application/json": dict(schema=schema)})
    return dict(openapi="3.1.1", paths={"/warehouse": dict(put=dict(responses={"201": response}))})

def action(db, key):
    return db.context(task_id=key, for_use=True, **scope)["matches"][0]["claims"][0]["action"]

def summary(signal):
    return (signal["state"], signal["reason"], signal["observed"]["sha256"])

def digest(path):
    return sha256(path.read_bytes()).hexdigest()

if mode == "before":
    original.mkdir()
    profile = original / "profile.json"
    write(profile, dict(workspace="lab", sources=[
        dict(kind="openapi", source="nullable", assertion="nullable", path="openapi.json",
             operation="PUT /warehouse 201 application/json", property=["seats"], conditions="local")]))
    write(original / "openapi.json", contract(True))
    initial, = Watch(profile).observe()
    db = Store(original / "history.db", watch=profile, actor="reader", strict=True)
    task = db.create_task("Warehouse", "Inspect", "Read", version="v1")["id"]
    db.claim_task(task, expected_revision=1)
    evidence = dict(kind="evidence", id="old", claim="allow", source="nullable", conditions="local",
                    project_version="v1", text="Measured", stance="supports", **initial["observed"])
    db.checkpoint_task(task, "Continue", "Observed", expected_revision=2, release=False,
                       entries=[dict(kind="claim", id="allow", text="Null permitted"), evidence])
    db.rebuild_index()
    first = action(db, task)
    assert first == "use"
    write(original / "openapi.json", contract(False))
    changed = db.scan()
    previous = changed["signals"][0]
    assert summary(previous)[:2] == ("unavailable", "empty_domain")
    db.scan(confirm=changed["digest"])
    blocked = action(db, task)
    assert blocked == "recheck"
    audit = db.audit()
    write(base / "fixture.json", dict(task=task, initial=initial, previous=previous, review=changed["digest"],
                                      evidence=evidence, audit=audit, sha256=digest(db.path)))
    print(canonical(dict(module=digest(Path(openapi.__file__)), initial=summary(initial), unchanged_source=first,
                         mixed_260=summary(previous), after_review=blocked, audit=audit)))
else:
    copy = base / mode
    shutil.copytree(original, copy)
    old = json.loads((base / "fixture.json").read_bytes())
    db = Store(copy / "history.db", create=False, watch=copy / "profile.json", actor="reader", strict=True)
    task = old["task"]
    assert db.audit() == old["audit"] and digest(db.path) == old["sha256"]
    restored = db.scan()
    current = restored["signals"][0]
    assert current["file_sha256"] == old["previous"]["file_sha256"]
    assert current["algorithm"] == old["previous"]["algorithm"]
    assert summary(current)[:2] == ("measured", "verified")
    assert current["observed"] == old["initial"]["observed"] != old["previous"]["observed"]
    assert restored["restorations"] and restored["digest"] != old["review"]
    blocked = action(db, task)
    assert blocked == "recheck"
    try:
        db.scan(confirm=old["review"])
        raise AssertionError("old review accepted")
    except ConflictError as exc:
        stale = str(exc)
    assert digest(db.path) == old["sha256"]
    db.scan(confirm=restored["digest"])
    after = action(db, task)
    assert after == "recheck"
    db.claim_task(task, expected_revision=5) if not db.get_task(task).get("lease_owner") else None
    revision = db.get_task(task)["revision"]
    try:
        db.finish_task(task, "Done", expected_revision=revision, conclusions=["allow"], **scope)
        raise AssertionError("old evidence accepted")
    except ConflictError as exc:
        refusal = str(exc)
    db.finish_task(task, "Done", expected_revision=revision, conclusions=["allow"], **scope,
                   entries=[dict(old["evidence"], id="fresh", **current["observed"])])
    fresh = action(db, task)
    assert fresh == "use" and digest(original / "history.db") == old["sha256"]
    print(canonical(dict(module=digest(Path(openapi.__file__)), same_file=True, audit_replayed=True,
                         mixed=summary(current), before_restore=blocked, after_restore=after, stale_digest=stale,
                         old_finish=refusal, fresh=fresh, audit=db.audit(), original_unchanged=True)))
