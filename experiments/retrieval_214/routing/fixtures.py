"""Открытые R3-01…08. Строим журналы и эталоны до сравнения маршрутов."""

from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
from random import Random
import sqlite3
import struct
import subprocess
from time import perf_counter
from unittest.mock import patch
from uuid import UUID

import continuum_next
from continuum_next import embeddings, store
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project


SEED = 2140315
TARGET = dict(version="v6", conditions="prod")
SIZES = (10, 100, 1000, 10000)
PATH = "src/invoices/deliver.ts"


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def save_lines(path, rows):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        for row in rows:
            print(canonical(row), file=out)


def index_bytes(conn):
    try:
        return conn.execute("""
            SELECT sum(pgsize) FROM dbstat WHERE name IN (
              SELECT name FROM sqlite_master WHERE tbl_name GLOB 'search_*')
        """).fetchone()[0]
    except sqlite3.OperationalError as exc:
        if "dbstat" not in str(exc):
            raise
    # SQLite в CPython для Windows часто собрана без dbstat. Считаем
    # освобождённые страницы только на одноразовой копии в оперативной памяти.
    with closing(sqlite3.connect(":memory:")) as copy:
        conn.backup(copy)
        size = copy.execute("PRAGMA page_size").fetchone()[0]
        before = copy.execute("PRAGMA freelist_count").fetchone()[0]
        for table in ("search_dirty", "search_snapshots", "search_terms", "search_vectors"):
            copy.execute(f"DROP TABLE IF EXISTS {table}")
        return size * (copy.execute("PRAGMA freelist_count").fetchone()[0] - before)


def journal(db, *, measure_index=True):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        events = sha256()
        for row in conn.execute("SELECT * FROM events ORDER BY seq"):
            events.update(canonical(row).encode("utf-8"))
        tasks, count = conn.execute("SELECT count(DISTINCT task_id), count(*) FROM events").fetchone()
        index_size = index_bytes(conn) if measure_index else None
    return dict(snapshot=events.hexdigest(), events=count, tasks=tasks, index_bytes=index_size)


class FixtureEncoder:
    """Два класса по слову в тексте. Проверяем курсор и потерю модели."""

    fingerprint = "r3-fixture-v1"

    @staticmethod
    def encode(text):
        marked = "harbor" in text.casefold()
        return struct.pack("<ff1528x", float(marked), float(not marked))

    @staticmethod
    def similarity(q, x):
        return float(q == x)


def worktrees(root):
    writer = root / "writer"
    writer.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_DATE="2026-01-02T03:04:05Z", GIT_COMMITTER_DATE="2026-01-02T03:04:05Z")

    def git(*args):
        command = ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                   "-c", "commit.gpgsign=false", "-c", "core.hooksPath=" + str(root / "no-hooks"), *args]
        return subprocess.run(command, cwd=writer, check=True, input="", text=True, env=env,
                              capture_output=True, timeout=30).stdout.strip()

    git("init", "--quiet", "-b", "fixture")
    head = git("commit-tree", git("mktree"), "-m", "R3 fixture")
    git("update-ref", "HEAD", head)
    git("worktree", "add", "--quiet", "--detach", str(root / "reader"))
    (writer / "draft.py").write_text("pending = True\n", encoding="utf-8")
    return writer


def note(writer, title, source, text, env="prod", version="v6"):
    return writer.remember(title, text, observation="Observed " + text, source=source,
                           sha256_hex=digest(source), conditions=env, project_version=version)


def pair(key, source, parents=(), env="prod"):
    return [dict(kind="claim", id=key, text="Verified " + key, requires=list(parents)),
            dict(kind="evidence", claim=key, id="obs." + key, source=source,
                 text="Measured " + key, conditions=env, project_version="v6",
                 sha256=digest(source), stance="supports")]


def checkpoint(writer, title, entries, *, release=True):
    task = writer.create_task(title, "Review measurements", "Inspect", writer.scope, version="v6")["id"]
    writer.claim_task(task, writer.scope, expected_revision=1)
    writer.checkpoint_task(task, "Run draft.py", "Ready for review", writer.scope, expected_revision=2,
                           entries=entries, release=release)
    return task


def resume(writer, add):
    task = checkpoint(writer, "Runtime baseline", pair("baseline", "runtime.txt"))
    add("ru", "Продолжи задачу в этой рабочей копии", "brief",
        dict(task_id=task, **TARGET), "resume", use={task: {"baseline": "Verified baseline"}},
        warnings=["checkout_changed"], revision=3, handoff=dict(task_id=task, revision=3))


def join(writer, add):
    ids = ["latency", "capacity", "quota"]
    for blocked in (False, True):
        entries = pair("meter", "common.csv")
        for key in ids:
            env = "stage" if blocked and key == "capacity" else "prod"
            entries.extend(pair(key, key + ".csv", ["meter"], env))
        task = checkpoint(writer, "Throughput checks", entries)
        use = {} if blocked else {task: {key: "Verified " + key for key in ["meter", *ids]}}
        add("reject" if blocked else "accept", "Can these three findings be used together?", "select",
            dict(task_id=task, claim_ids=ids, **TARGET), "joint", use=use, revision=3,
            edges=[[key, "meter"] for key in ids], observations=["obs." + key for key in ["meter", *ids]],
            blocked=["capacity"] if blocked else [])


def path(writer, add, count=10, same=3):
    text = "Wait for the delivery receipt"
    task = note(writer, "Invoice delivery", PATH, text)["task_id"]
    for index in range(1, count):
        source = PATH if index < same else f"queue/worker{index}.ts"
        row = note(writer, "Invoice batch", source, f"Queue batch {index}",
                   env="stage" if index % 2 else "prod", version="v5" if index % 2 == 0 else "v6")
        if index % 7 == 0:
            writer.withdraw_note(row["task_id"], expected_revision=row["revision"], reason="No longer used")
    for suffix, query, mode in (("posix", PATH, None), ("windows", PATH.replace("/", "\\"), None),
                                ("override", PATH, "recall")):
        request = dict(query=query, **TARGET)
        if mode:
            request["mode"] = mode
        add(suffix, query, mode or "next_step", request, "path", source=PATH,
            use={task: {"note": text}}, same_source=same)


def conflict(writer, add):
    source = "src/orders/validate.ts"
    entries = pair("accepted", source)
    entries.append(dict(entries[-1], id="counter", stance="contradicts", text="Rejected"))
    task = checkpoint(writer, "Validation", entries)
    add("conflict", source, "next_step", dict(query=source, **TARGET), "conflict",
        task_id=task, warnings=["contested"])


def question(writer, add):
    use = {}
    for index, value in enumerate(("15 s", "20 s", "25 s", "30 s", "35 s", "40 s")):
        text = f"Harbor timeout / тайм-аут Harbor: {value}"
        row = note(writer, "Harbor timeout", f"profiles/harbor{index}.ini", text)
        use[row["task_id"]] = {"note": text}
    for suffix, query in (("normal", "What timeout applies to Harbor?"),
                          ("ru", "Какие тайм-ауты заданы для Harbor?"),
                          ("en", "Which timeouts are configured for Harbor?")):
        fault = suffix != "normal"
        add(suffix, query, "recall", dict(query=query, **TARGET),
            "question", use=use, best="recall" if fault else "context", routes=["recall", "context"],
            encoder="fails_after_first" if fault else "off", warnings=["encoder_fallback"] if fault else [])


def history(writer, add):
    task = checkpoint(writer, "Monitor baseline", pair("cutoff", "cutoff.csv"), release=False)
    writer.checkpoint_task(task, "Repeat", "Withdrawn", writer.scope, expected_revision=3,
                           entries=[dict(kind="withdraw", target="obs.cutoff", reason="Sensor changed")])
    add("diff", "Сравни две ревизии задачи", "task_diff", dict(task_id=task, from_revision=3, to_revision=4),
        "diff", observation="obs.cutoff", claim="cutoff")
    args = dict(kind="constraint", scope="shipping", source="zone.ts", conditions="prod",
                version="meter-v2", project_version="v6", expected_revision=0, reason="Shipping zone")
    original = writer.publish_rule("zone", "Zone is open", writer.scope, **args)["id"]
    copy = writer.publish_rule("coast", "Harbor is accessible", writer.scope,
                               origin_task=original, origin_evidence="primary", **args)["id"]
    writer.retire_rule("zone", "New regulation", writer.scope, expected_revision=1)
    add("trace", "Why is the coast rule no longer valid?", "rule_trace", dict(key="coast", **TARGET),
        "trace", steps=[copy, original], warnings=["retired"])


def plan(writer, add):
    affected = {}
    for size in (4, 3, 2, 1):
        source = f"db/snapshot{size}.csv"
        affected[source] = []
        for index in range(size):
            task = checkpoint(writer, f"Restore {size}-{index}", pair("limit", source), release=False)
            writer.verify_source(task, "obs.limit", writer.scope, expected_revision=3, conditions="prod",
                                 reason="Source drift", sha256=digest(source + " changed"))
            affected[source].append(task)
    add("three", "Какие проверки восстановят больше решений за три шага?", "recheck_plan",
        dict(max_checks=3, **TARGET), "plan", affected=affected, sources=list(affected)[:3], covered=9)


def ambiguous(writer, add):
    services = {}
    for env in ("stage", "prod"):
        row = note(writer, "DeltaGateway", env + "/gateway.py", "Use " + env + " gateway", env)
        services[row["task_id"]] = env
    for suffix, query in (("en", "DeltaGateway"), ("ru", "Как настроен DeltaGateway?")):
        add(suffix, query, "context", dict(query=query, version="v6"), "ambiguous",
            routes=["context", "recall", "clarify"], services=services, clarify=["conditions"])


def unknown(writer, add):
    note(writer, "Unrelated baseline", "map.txt", "Use map")
    query = "Какие параметры заданы для ZephyrQuasar?"
    add("missing", query, "recall", dict(query=query, **TARGET), "missing",
        routes=["recall", "context"], encoder="unavailable", warnings=["encoder_fallback"])
    add("archive", query, "describe_project", dict(query=query, mode="archive_search"), "archive",
        routes=["archive_search", "archive", "describe_project"], encoder="unavailable")


FAMILIES = {"resume": (1, resume), "join": (2, join), "path": (3, path), "conflict": (3, conflict),
            "question": (4, question), "history": (5, history), "plan": (6, plan),
            "ambiguous": (7, ambiguous), "unknown": (8, unknown)}


def build(root: Path, extended=False):
    root.mkdir(parents=True)
    inputs, labels, projects = [], [], {}
    groups = [(name, 10, 3) for name in FAMILIES]
    if extended:
        groups.extend(("path", count, 3) for count in SIZES[1:])
        groups.extend(("path", 100, same) for same in (10, 50, 100))

    for name, count, same in groups:
        number, generate = FAMILIES[name]
        scale = name == "path" and count != 10
        group = f"path-{count}-{same}" if scale else name
        folder = root / group
        folder.mkdir()
        reader = folder / "reader"
        if name == "resume":
            source = worktrees(folder)
        else:
            reader.mkdir()
            source = reader
        model = folder / "encoder" if name == "question" else None
        writer = ProjectStore(resolve_project(source, folder / "profile"), actor="fixture", strict=True)

        def add(suffix, text, manual, request, kind, *, best=None, routes=None, use=None, warnings=None,
                encoder="off", clarify=None, **requirements):
            case_id = f"R3-{number:02d}-{suffix}" + (f"-{count}-{same}" if scale else "")
            inputs.append(dict(case_id=case_id, family="path" if number == 3 else name,
                               group=group, split="scale" if scale else "development",
                               seed=SEED, question=text, request=request, encoder=encoder))
            labels.append(dict(case_id=case_id, kind=kind, manual=manual, best=best or manual,
                               routes=routes or [manual], use=use or {}, required_warnings=warnings or [],
                               clarify=clarify or [], **requirements))

        random = Random(f"{SEED}:{name}")
        start = perf_counter()
        with patch.object(store.uuid, "uuid4", lambda: UUID(int=random.getrandbits(128), version=4)), \
                patch.object(store.time, "time", return_value=1767333905):
            if name == "path":
                generate(writer, add, count, same)
            else:
                generate(writer, add)
        written = perf_counter()
        writer.encoder_dir = model
        with patch.object(embeddings, "load", return_value=FixtureEncoder()):
            writer.rebuild_index(writer.scope)
        indexed = perf_counter()
        project = resolve_project(reader, folder / "profile")
        assert project.db == writer.path
        assert (writer.project.location.checkout != project.location.checkout) == (name == "resume")
        projects[group] = dict(journal(writer.path), project=project.describe(), database=file_hash(writer.path),
                               write_ms=(written-start)*1000, index_ms=(indexed-written)*1000)
    save_lines(root / "inputs.jsonl", inputs)
    save_lines(root / "labels.jsonl", labels)
    sources = [Path(__file__), Path(__file__).with_name("PLAN.md"), root / "inputs.jsonl", root / "labels.jsonl"]
    save_lines(root / "manifest.json", [dict(seed=SEED, version=continuum_next.__version__, projects=projects,
                                           files={p.name: file_hash(p) for p in sources})])
    print(f"{len(inputs)} cases, {len(projects)} journals")
