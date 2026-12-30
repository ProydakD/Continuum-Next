"""Открытые семейства R1. Разметка задаётся сценарием независимо от читателя."""
from contextlib import closing, contextmanager, nullcontext
from hashlib import sha256
import itertools
import json
from pathlib import Path
import random
import sqlite3
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

SEED = 214013
BASE = "84e7ae9194c3211acac6a7d608ae2efbd2163a63"
FAMILIES = ("source", "symbol", "evidence", "conflict", "withdrawal", "origin", "watch", "scale")
WATCH_FILE = "pyproject.toml"


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", "utf-8", newline="\n")


def digest(text):
    return sha256(text.encode()).hexdigest()


def load_package(repo):
    start = time.perf_counter()
    sys.path.insert(0, str(repo))
    import continuum_next
    import continuum_next.memory

    elapsed = (time.perf_counter() - start) * 1000
    package = repo / "continuum_next"
    if Path(continuum_next.__file__).resolve().parent != package:
        raise RuntimeError(f"Wrong package loaded: {continuum_next.__file__}")
    files = {path.name: sha256(path.read_bytes()).hexdigest() for path in sorted(package.glob("*.py"))}
    return dict(version=continuum_next.__version__, package_sha256=digest(json.dumps(files)),
                import_ms=elapsed, python=sys.version, sqlite=sqlite3.sqlite_version)


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True, encoding="utf-8").strip()


def watch_checkout(source, path):
    git(source, "clone", "--quiet", "--no-checkout", "--shared", str(source), str(path))
    git(path, "sparse-checkout", "set", "--no-cone", "/" + WATCH_FILE)
    git(path, "checkout", "--quiet", "--detach", BASE)
    if git(path, "status", "--porcelain") or git(path, "rev-parse", "HEAD") != BASE:
        raise RuntimeError("Expected a clean checkout at " + BASE)


def project(root, profile, name):
    from continuum_next.projects import resolve_project

    location = root / name
    location.mkdir(parents=True, exist_ok=True)
    identity = resolve_project(location, profile).identity
    file = profile / "bindings" / (identity + ".json")
    if not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        setup = dict(schema=1, workspace="r1-" + name)
        if name == "watch":
            manifest = dict(workspace=setup["workspace"], sources=[
                dict(kind="toml_key", path=WATCH_FILE, key=["project", "version"],
                     source=WATCH_FILE, conditions="prod")])
            watch = file.with_suffix(".watch.json")
            dump(watch, manifest)
            setup["watch_sha256"] = sha256(watch.read_bytes()).hexdigest()
        dump(file, setup)
    return resolve_project(location, profile)


@contextmanager
def seeded_events(name):
    """Фиксируем только генерацию событий. Длительности всегда измеряет perf_counter."""
    import continuum_next.store as module

    generator = random.Random(f"{SEED}-{name}")
    clock = itertools.count(1798000000)
    ids = SimpleNamespace(uuid4=lambda: UUID(int=generator.getrandbits(128), version=4))
    source_time = SimpleNamespace(time=lambda: next(clock), monotonic=time.monotonic, sleep=time.sleep)
    with patch.object(module, "uuid", ids), patch.object(module, "time", source_time):
        yield


def note(title, marker, source, env="prod", version="v9", *, observation=None, sha=None):
    return dict(title=title, text="Outcome " + str(marker), observation=observation or "Reading " + str(marker),
                source=source, conditions=env, project_version=version, sha256_hex=sha or digest(source))


def allowed(text, source, evidence="basis"):
    return dict(action="use", text=text, evidence=evidence, source=source)


def expected_note(item, action="use"):
    row = allowed(item["text"], item["source"]) if action == "use" else dict(action=action)
    return {"note": row}


class Suite:
    def __init__(self, path, smoke):
        self.path = path
        self.smoke = smoke
        self.inputs = {}
        self.labels = {}
        self.snapshots = {}

    def open(self, name):
        from continuum_next.memory import ProjectStore

        self.name = name
        self.store = ProjectStore(project(self.path / "trees", self.path / "profile", name),
                                  actor="experiment", strict=True)
        return self.store

    def snapshot(self, key=None, **counts):
        store = self.store
        key = key or self.name
        dest = self.path / (key + ".sqlite3")
        with closing(sqlite3.connect(store.path)) as conn, closing(sqlite3.connect(dest)) as copy:
            conn.backup(copy)
        self.snapshots[key] = dict(project=self.name, **store.audit(store.scope), **counts)

    def query(self, family, suffix, text, rows, *, targets=(), warnings=(), env="prod", version="v9",
              focus=None, links=None, state=None, snapshot=None, first_use=False):
        case_id = f"R1-{FAMILIES.index(family) + 1:02d}-{suffix}"
        if case_id in self.inputs:
            raise ValueError(case_id)
        self.inputs[case_id] = dict(family=family, snapshot=snapshot or self.name, query=text, task_id=focus,
                                    conditions=env, version=version, state=state)
        self.labels[case_id] = dict(rows=rows, targets=list(targets), warnings=list(warnings),
                                    links=links or {}, first_use=first_use)


def source_cases(suite):
    store = suite.open("source")
    with store._tx(write=True) as conn, patch.object(store, "_tx", lambda **kwargs: nullcontext(conn)):
        rows, target, path = source_grid(store)
    suite.snapshot(same_address=96, wrong_version=84)
    suite.query("source", "posix", path, rows, targets=[target])
    suite.query("source", "windows", path.replace("/", "\\"), rows, targets=[target])


def source_grid(store):
    path = "warehouse/parcels.ts"
    titles = ["ParcelCheck", "ParcelLedger", "Обработка посылки", "Обработка статуса"]
    rows = {}
    for number, (version, env) in enumerate(itertools.product(
            ["v9", "v8", "v7", "v6", "v5", "v4", "v3", "v2"],
            ["prod", "stage", "dev", "qa", "test", "local", "east", "west", "ci", "sim", "uat", "demo"])):
        item = note(titles[number % 4], number, path, env, version)
        key = store.remember(**item)["task_id"]
        if not number:
            target = key
        rows[key] = expected_note(item, "recheck" if number else "use")
    for number in range(7):
        store.remember(**note(titles[number % 4], f"other{number}", f"warehouse/parcels{number}.ts", "stage"))
    return rows, target, path


def symbols(suite):
    names = ["BatchRouter.sendPacket", "BatchRouter.sendPacket$", "_BatchRouter.sendPacket",
             "BatchRouter.sendPacket_"]
    for order, names_in_order in enumerate((names, names[::-1])):
        store = suite.open("symbols" + str(order))
        labels = {}
        for name in names_in_order:
            index = names.index(name)
            item = note(name + "()" if index % 2 else "Call result", index, "router.js",
                        observation="Marker " + str(index) if index % 2 else "const fn = " + name + "();")
            labels[name] = {store.remember(**item)["task_id"]: expected_note(item)}
        suite.snapshot(same_address=len(names))
        for index, name in enumerate(names):
            suite.query("symbol", f"{order}-{index}", name + "()", labels[name], targets=labels[name])
        suite.query("symbol", f"missing-{order}", "BatchRouter.sendPacket$$()", {})


def task(store, title, entries, related=None):
    key = store.create_task(title, "Read", "Check", store.scope, version="v9", related=related)["id"]
    store.claim_task(key, store.scope, expected_revision=1)
    store.checkpoint_task(key, "Compare", "Saved", store.scope, expected_revision=2, entries=entries)
    return key


def proof(key, claim, source, env, stance="supports"):
    return dict(kind="evidence", id=key, claim=claim, stance=stance, source=source, conditions=env,
                project_version="v9", text="Reading " + key, sha256=digest(source))


def warning(key, reason, claim="note"):
    return dict(task=key, reason=reason, claim=claim)


def evidence(suite):
    store = suite.open("evidence")
    path = "pricing/bands.ts"
    sibling = "shipping/zones.ts"
    mixed = task(store, "Boundary catalog", [
        dict(kind="claim", id="bands", text="Tier B"),
        proof("a", "bands", path, "stage"),
        dict(kind="claim", id="zones", text="Zone C"),
        proof("b", "zones", sibling, "prod")])
    prod = {"bands": dict(action="recheck"), "zones": allowed("Zone C", sibling, "b")}
    stage = {"bands": allowed("Tier B", path, "a"), "zones": dict(action="recheck")}
    suite.query("evidence", "negative", path, {mixed: prod}, warnings=[warning(mixed, "conditions_different", "bands")])
    suite.query("evidence", "stage", path, {mixed: stage}, env="stage", targets=[mixed])

    alt = "signals/window.ts"
    multiple = task(store, "Beacon analytics", [
        dict(kind="claim", id="signal", text="Beacon measurement"),
        proof("stage", "signal", alt, "stage"), proof("prod", "signal", alt, "prod")], [mixed])
    correct = {"signal": allowed("Beacon measurement", alt, "prod")}
    suite.query("evidence", "multiple", alt, {multiple: correct}, targets=[multiple])
    suite.query("evidence", "linked", alt, {multiple: correct, mixed: prod},
                targets=[multiple], focus=multiple, links={mixed: {"relation": "linked"}})
    competition = {multiple: correct}
    for number in range(7):
        item = note("Beacon analytics measurement precision", number, f"signals/w{number}.ts", "stage")
        competition[store.remember(**item)["task_id"]] = expected_note(item, "recheck")
    suite.query("evidence", "partial", "beacon analytics measurement precision", competition, targets=[multiple])
    suite.snapshot(same_address=1)


def conflicts(suite):
    store = suite.open("conflict")
    path = "routing/delta.ts"
    rows = {}
    for n in range(6):
        item = note("Summary", n, path)
        rows[store.remember(**item)["task_id"]] = expected_note(item)
    contested = task(store, "Route changes", [
        dict(kind="claim", id="routes", text="Six routes"),
        proof("initial", "routes", path, "prod"), proof("retry", "routes", path, "prod", "contradicts")])
    rows[contested] = {"routes": dict(action="recheck")}
    for n in range(7):
        store.remember(**note("Route changes", n, f"routing/delta{n}.ts", "stage"))
    suite.snapshot(same_address=7)
    suite.query("conflict", "counter", path, rows, warnings=[warning(contested, "contested", "routes")],
                first_use=True)


def withdrawals(suite):
    store = suite.open("withdrawal")
    path = "sync/mailer.ts"
    first = note("DeliveryWindow", 0, path)
    prior = store.remember(**first)["task_id"]
    rows = {prior: expected_note(first, "exclude")}
    links = {}
    for n in (1, 2):
        item = note("DeliveryWindow", n, path)
        key = store.correct_note(prior, expected_revision=3, reason="Updated", **item)["task_id"]
        links[prior] = {"superseded_by": key}
        rows[key] = expected_note(item, "exclude" if n == 1 else "use")
        prior = key
    independent = note("DeliveryWindow", 3, path)
    second = store.remember(**independent)["task_id"]
    rows[second] = expected_note(independent)
    for n in range(4, 10):
        item = note("DeliveryWindow", n, path)
        key = store.remember(**item)["task_id"]
        store.withdraw_note(key, expected_revision=3, reason="Removed")
        rows[key] = expected_note(item, "exclude")
    suite.snapshot(same_address=len(rows), withdrawn=8)
    suite.query("withdrawal", "chain", path, rows, targets=[prior, second], links=links)
    for index, focus in enumerate([*links, prior, key]):
        targets = [focus] if focus == prior else []
        warnings = [] if targets else [warning(focus, "withdrawn")]
        suite.query("withdrawal", f"focus-{index}", path, rows, targets=targets,
                    warnings=warnings, links=links, focus=focus)


def origins(suite):
    store = suite.open("origin")
    source = "audit/rates.ts"
    original = store.remember(**note("Initial check", 1, source))["task_id"]
    params = dict(workspace=store.scope, kind="constraint", scope="billing", conditions="prod",
                  reason="Observed", source=source, sha256=digest(source), expected_revision=0)
    copy = store.publish_rule("RateLock", "RateLock enabled", origin_task=original,
                              origin_evidence="basis", require_origin=True, **params)["id"]
    other = store.publish_rule("old", "RateLock legacy", project_version="v7", **params)["id"]
    store.withdraw_note(original, expected_revision=3, reason="Invalidated measurement")
    suite.snapshot(same_address=3, withdrawn=1, wrong_version=1)
    rows = {key: {"rule": dict(action="recheck")} for key in (copy, other)}
    rows[copy]["rule"]["origin_issue"] = dict(task_id=original, claim="note", reason="observation_withdrawn")
    suite.query("origin", "revoked", "RateLock", rows, warnings=[warning(copy, "observation_withdrawn", "rule")])


def watches(suite, source):
    watch_checkout(source, suite.path / "trees" / "watch")
    store = suite.open("watch")
    sha = store.watch.observe()[0]["observed"]["sha256"]
    active = {}
    for n in range(7):
        item = note("Project version", n, WATCH_FILE, sha=sha, version=BASE)
        active[store.remember(**item)["task_id"]] = expected_note(item)
    suite.snapshot(same_address=7)
    suite.query("watch", "clean", WATCH_FILE, active, targets=active, state="clean", version=BASE)
    blocked = {key: {"note": dict(action="recheck")} for key in active}
    for state, reason in (("dirty", "stale"), ("missing", "watch_unconfirmed")):
        suite.query("watch", state, WATCH_FILE, blocked, state=state, version=BASE,
                    warnings=[warning("*", reason)])


def scale(suite):
    store = suite.open("scale")
    path = "orbits/helios.rs"
    rows = {}
    for n, env in enumerate(("prod", "stage")):
        item = note("Маяк орбиты orbital beacon", n, path, env)
        rows[store.remember(**item)["task_id"]] = expected_note(item, "recheck" if n else "use")
    target = next(iter(rows))
    count = len(rows)
    withdrawn = wrong_version = stale = 0
    for size in ([10, 100] if suite.smoke else [10, 100, 1000, 10000]):
        # Группировка ускоряет только изготовление снимка. Стоимость записи измеряет run.py.
        lag_source = f"records/lag{size}.bin"
        with store._tx(write=True) as conn, patch.object(store, "_tx", lambda **kwargs: nullcontext(conn)):
            for n in range(count, size):
                retire = n % (8 if size <= 100 else 25) == 0
                older = n % (3 if size <= 100 else 5) == 0
                outdated = not retire and n % (7 if size <= 100 else 51) == 3
                source = lag_source if outdated else f"records/series{n}.bin"
                item = note("Background", n, source, version="v7" if older else "v9")
                key = store.remember(**item)["task_id"]
                if retire:
                    store.withdraw_note(key, expected_revision=3, reason="Obsolete")
                withdrawn += int(retire)
                wrong_version += int(older)
        review = dict(source=lag_source, workspace=store.scope, conditions="prod",
                      sha256=digest(lag_source + "-changed"), reason="New measurement")
        change = store.impact(**review)
        store.impact(**review, confirm=change["digest"])
        stale += change["affected_tasks"]
        count = size
        snapshot = "scale" + str(size)
        suite.snapshot(snapshot, same_address=2, wrong_version=wrong_version, withdrawn=withdrawn, stale=stale)
        for label, query in (("exact", path), ("ru", "маяк орбиты"), ("en", "orbital beacon")):
            suite.query("scale", f"{label}-{size}", query, rows, targets=[target], snapshot=snapshot)


def prepare(repo, source, path, smoke):
    path.mkdir(parents=True)
    package = load_package(repo)
    suite = Suite(path, smoke)
    elapsed = {}
    for build in (source_cases, symbols, evidence, conflicts, withdrawals, origins, watches, scale):
        started = time.perf_counter()
        with seeded_events(build.__name__):
            if build is watches:
                build(suite, source)
            else:
                build(suite)
        elapsed[build.__name__] = (time.perf_counter() - started) * 1000
    dump(path / "inputs.json", dict(seed=SEED, split="development", smoke=smoke, package=package,
                                    snapshots=suite.snapshots, cases=suite.inputs, generation_ms=elapsed))
    dump(path / "labels.json", suite.labels)
    print(f"Prepared {len(suite.snapshots)} snapshots, {len(suite.inputs)} queries in {path}")
