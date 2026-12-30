"""Создать два снимка, запросы и независимую разметку R2 в новом каталоге."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import time
from unittest.mock import patch
from uuid import UUID

SEED = 214014
TARGET = dict(conditions="prod", version="v2")
CAP = 24576
FAMILIES = ["chain", "diamond", "namespace", "alternatives", "budget", "followup", "brief", "archive"]
ARCHIVE_TITLE = "FluoriteGate"
DRAFT = "Inspect private-draft.js before enabling the migration"


def raw(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def save(path, obj):
    path.write_bytes(raw(obj) + b"\n")


def fingerprint(repo):
    return sha256(raw({p.name: sha256(p.read_bytes()).hexdigest()
                       for p in (repo / "continuum_next").glob("*.py")})).hexdigest()


def worktrees(root):
    writer = root / "writer"
    writer.mkdir()
    git_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    git_env.update(GIT_AUTHOR_DATE="2020-01-01T10:00:00Z", GIT_COMMITTER_DATE="2020-01-01T10:00:00Z")

    def git(*args):
        subprocess.run(["git", "-c", "user.name=R2", "-c", "user.email=r2@example.invalid",
                        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=" + str(root / "nohooks"),
                        *args], cwd=writer, check=True, timeout=30, env=git_env, capture_output=True)

    git("init", "-q")
    (writer / "package.json").write_bytes(b'{"engines":{"node":">=20"}}')
    git("add", "package.json")
    git("commit", "-qm", "Synthetic worktree")
    git("worktree", "add", "-q", "--detach", str(root / "reader"))
    (writer / "private-draft.js").write_bytes(b"export const draft = true")


def archive(root, profile):
    from continuum_next.mempalace_import import import_drawers
    from continuum_next.projects import bind_archive, resolve_project

    quote = ARCHIVE_TITLE + "\n" + "Протокол измерения температуры. " * 204 + "Archive-only quote."
    source = root / "history.json"
    save(source, [dict(wing="lab", id="historical", content=quote)])
    target = profile / "archives" / "notes.sqlite3"
    args = dict(wing="lab", workspace="lab", target=target, working_db=root / "unused.db")
    preview = import_drawers(source, **args)
    result = import_drawers(source, apply=True, expected_sha256=preview["sha256"], **args)
    assert result["imported"] == 1
    row = dict(wing="lab", group="notes", key="notes", verified=1, dbsha=sha256(target.read_bytes()).hexdigest())
    catalog = target.parent / "catalog.json"
    save(catalog, dict(schema=1, projects=[row]))
    directory = profile / "dist"
    directory.mkdir()
    (directory / "catalog.sha256").write_text(sha256(catalog.read_bytes()).hexdigest(), encoding="ascii")
    project = resolve_project(root / "reader", profile)
    bind_archive(project, "lab", bind_archive(project, "lab")["digest"])
    return quote


def observation(key, quote, env="prod", source=None):
    return dict(kind="evidence", id=f"{key}.{env}", claim=key, stance="supports",
                conditions=env, text=quote, source=source or f"src/{key}.{env}", version="meter")


def nodes(parents, quote):
    for i, required in enumerate(parents):
        key = f"n{i:03}"
        yield dict(kind="claim", id=key, text="Decision " + key, requires=[f"n{j:03}" for j in required])
        yield observation(key, key + " " + quote)


def chain(n):
    return [[]] + [[i] for i in range(n - 1)]


def checkpoint(store, task, entries, proposal="Recheck measurements"):
    return store.checkpoint_task(task["id"], proposal, "Measurement", store.scope, entries=entries,
                                 expected_revision=task["revision"], release=False)


def task_with(store, title, entries, proposal="Recheck measurements"):
    new = store.create_task(title, "Review", "Inspect", store.scope, version="v2")
    task = store.claim_task(new["id"], store.scope, expected_revision=1)
    batch = []
    for entry in entries:
        if len(batch) == 64 or len(raw(batch + [entry])) > 16384:
            task = checkpoint(store, task, batch, proposal)
            batch = []
        batch.append(entry)
    return checkpoint(store, task, batch, proposal)


def joint(store, task, ids, target):
    return store.select(task["id"], ids, store.scope, joint=True, **target)


def boundary(root):
    """Фиксированная длина ID и head позволяет подобрать только размер входной строки."""
    from continuum_next import Store

    scratch = Store(root / "boundary.db", actor="r2", scope="lab")
    entries = list(nodes(chain(12), "Ж" * 550))
    probe = task_with(scratch, "Threshold", entries)
    measured = len(raw(joint(scratch, probe, ["n011"], TARGET)))
    padding, extra = divmod(CAP - measured, 12)
    for i, row in enumerate(entries[1::2]):
        row["text"] += "a" * (padding + int(i < extra))
    return entries


def publish(store, name, revision):
    return store.publish_rule(name, f"QuartzLens {name} statement {revision}", store.scope, kind="constraint",
                              scope="client", reason=f"QuartzLens {name} quote {revision}", source=f"{name}.js",
                              version="meter", conditions="prod", expected_revision=revision - 1,
                              project_version="v2")


def generate(root):
    from continuum_next import __version__
    from continuum_next.memory import ProjectStore
    from continuum_next.projects import resolve_project

    before = root / "before"
    quote = archive(root, before)
    reader = ProjectStore(resolve_project(root / "reader", before), actor="r2")
    writer = ProjectStore(resolve_project(root / "writer", before), actor="r2")
    queries, labels = [], {}
    phase = "before"

    def record(number, name, tool, args, expected):
        assert name not in labels
        queries.append(dict(case_id=f"R2-{number:02}", family=FAMILIES[number - 1], sample=name,
                            phase=phase, tool=tool, args=args))
        labels[name] = expected

    def graph(number, name, task, ids, entries, *, refusal=None, blocked=(), target=TARGET, forbidden=()):
        reference = joint(reader, task, ids, target)
        assert reference["revision"] == task["revision"] and reference["head"] == task["head"]
        claims = [row for row in entries if row["kind"] == "claim"]
        evidence = [row for row in entries if row["kind"] == "evidence" and row["conditions"] == "prod"]
        if refusal:
            assert reference["joint"] == dict(usable=False, reason=refusal, blocking_ids=list(blocked), target_count=0)
            assert not reference["basis"] and not reference["included"]
            forbidden = [row["text"] for row in entries if "text" in row]
        else:
            assert reference["joint"] == dict(usable=True, target=TARGET, target_count=1)
            assert sorted(row["id"] for row in reference["included"]) == sorted(ids)
            rows = reference["included"] + reference["basis"]
            assert sorted((c["id"], c["text"], c.get("requires", [])) for c in claims) == sorted(
                (r["id"], r["text"], r.get("requires", [])) for r in rows)
            assert sorted((o["claim"], o["id"], o["text"]) for o in evidence) == sorted(
                (r["id"], o["id"], o["text"]) for r in rows for o in r["evidence"])
        record(number, name, "select", dict(task_id=task["id"], claim_ids=ids, joint=True, **target),
               dict(full=reference, forbidden=list(forbidden), actions=["reject" if refusal else "use"]))
        return len(raw(reference))

    def positive(number, name, parents, quote, ids):
        entries = list(nodes(parents, quote))
        task = task_with(reader, name, entries)
        graph(number, name, task, ids, entries)
        return task

    long = "Проверка ключа для заявки, измерение успешно.\n" * 26
    positive(1, "single", chain(1), long, ["n000"])
    positive(1, "twelve", chain(12), long, ["n011"])
    diamond = [[], [0], [0], [1], [3], [4, 2], [2], [6], [7, 3], [5, 8], [9], [9, 0]]
    positive(2, "branches", diamond, long, ["n010", "n011"])

    def publications(revision):
        expected = {}
        for name in ("left", "right"):
            task = publish(reader, name, revision)
            statement = f"QuartzLens {name} statement {revision}"
            text = f"QuartzLens {name} quote {revision}"
            entries = [dict(kind="claim", id="rule", text=statement),
                       dict(kind="evidence", id="primary", claim="rule", text=text, conditions="prod")]
            graph(3, f"{name}-{revision}", task, ["rule"], entries)
            expected[task["id"]] = dict(revision=revision, head=task["head"], claim=statement, quote=text)
        for tool in ("context", "recall"):
            args = dict(query="QuartzLens", limit=1, strict=True, page="first", **TARGET)
            args.update(dict(for_use=True) if tool == "context" else dict(include_archive=False))
            record(3, f"{tool}-{revision}", tool, args, dict(tasks=expected, actions=["use"]))

    publications(1)
    alternatives = []
    for key, envs in (("A", ["prod"]), ("B", ["stage"]), ("C", ["stage", "prod"])):
        alternatives.append(dict(kind="claim", id=key, text=f"Thesis {key}"))
        alternatives.extend(observation(key, f"Quote {key} {env}", env) for env in envs)
    task = task_with(reader, "Alternatives", alternatives)
    graph(4, "incompatible", task, list("ABC"), alternatives, refusal="no_common_target",
          blocked=["A", "B"], target=dict(version="v2"))

    positive(5, "short", chain(1), "ok", ["n000"])
    positive(5, "unicode", chain(6), "👩‍🔬測定" * 200, ["n005"])
    many = positive(5, "many", chain(96), "Датчик проверен. " * 6, ["n095"])
    exact = boundary(root)
    for delta in (-1, 0, 1):
        name = f"threshold-{CAP + delta}"
        entries = [*exact[:-1], {**exact[-1], "text": exact[-1]["text"][:-1] + "a" * (delta + 1)}]
        threshold = task_with(reader, name, entries)
        assert graph(5, name, threshold, ["n011"], entries) == CAP + delta

    origin = [dict(kind="claim", id="load", text="Acceptable load"),
              observation("load", "Original latency quote.", source="metrics/load.csv")]
    source = task_with(reader, "Load", origin)
    graph(6, "source", source, ["load"], origin)
    reader.publish_rule("latency", "Publish limit", reader.scope, kind="business", scope="api", reason="Observed",
                        source="metrics/load.csv", conditions="prod", version="meter", expected_revision=0,
                        origin_task=source["id"], origin_evidence="load.prod")

    def trace(usable):
        params = dict(key="latency", strict=True, **TARGET)
        result = reader.rule_trace(workspace=reader.scope, **params)
        assert result["usable_with_origin"] is usable
        if not usable:
            assert result["steps"][-1]["reasons"] == ["observation_withdrawn"]
        record(6, "trace-" + phase, "rule_trace", params, dict(full=result, actions=["use" if usable else "recheck"]))

    trace(True)
    work = task_with(writer, "Runtime", [dict(kind="claim", id="runtime", text="Node >=20"),
                     dict(kind="evidence", id="engine", claim="runtime", source="package.json", conditions="prod",
                          text="Read engines.node", stance="supports",
                          sha256=sha256((root / "writer" / "package.json").read_bytes()).hexdigest())], DRAFT)
    for tool, args in (("brief", dict(task_id=work["id"], strict=True)), ("next_step", dict(query="package.json"))):
        record(7, tool, tool, dict(**args, **TARGET),
               dict(task_id=work["id"], revision=work["revision"], head=work["head"], actions=["use"],
                    required_warnings=["checkout_changed"], forbidden=[DRAFT], claim="runtime"))

    current = reader.remember(ARCHIVE_TITLE, "Proposed measurement")
    record(8, "historical", "recall", dict(query=ARCHIVE_TITLE, strict=True, **TARGET),
           dict(task_id=current["task_id"], wing="lab", text=quote, actions=["recheck"]))
    phase = "after"
    after = root / phase
    initial = reader.audit(reader.scope)
    shutil.copytree(before, after)
    reader = ProjectStore(resolve_project(root / "reader", after), actor="r2")
    publications(2)
    for predecessor in ("left-1", "right-1", "source"):
        number = 6 if predecessor == "source" else 3
        record(number, predecessor + "-pin", "handoff", dict(predecessor=predecessor),
               dict(full=labels[predecessor]["full"], actions=["history"]))
    for predecessor in ("context-1", "recall-1", "many"):
        number = 5 if predecessor == "many" else 3
        record(number, predecessor + "-stale", "continuation", dict(predecessor=predecessor),
               dict(actions=["restart"]))
    extra = observation("B", "Quote B prod")
    task = checkpoint(reader, task, [extra])
    graph(4, "consistent", task, list("ABC"), [*alternatives, extra], target=dict(version="v2"),
          forbidden=["Quote B stage", "Quote C stage"])
    checkpoint(reader, many, [dict(kind="claim", id="new", text="Later reading")])
    source = checkpoint(reader, source, [dict(kind="withdraw", target="load.prod", reason="Superseded")])
    graph(6, "withdrawn", source, ["load"], origin, refusal="unusable_claims", blocked=["load"])
    trace(False)
    save(root / "inputs.json", queries)
    save(root / "labels.json", labels)
    return dict(seed=SEED, split="development", version=__version__, snapshots=dict(before=initial,
                after=reader.audit(reader.scope)), db=str(reader.path.relative_to(after)), queries=len(queries))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args()
    root = options.out.resolve()
    repo = options.repo.resolve(strict=True)
    if not (repo / "continuum_next" / "__init__.py").is_file() or sys.flags.optimize:
        parser.error("Provide unpacked source modules and run without -O")
    sys.path.insert(0, str(repo))
    start = time.perf_counter()
    root.mkdir(parents=True)
    worktrees(root)
    rng = random.Random(SEED)
    with patch("continuum_next.store.uuid.uuid4", side_effect=lambda: UUID(int=rng.getrandbits(128))), \
            patch("continuum_next.store.time.time", return_value=1577872800):
        report = generate(root)
    report.update(source_sha256=fingerprint(repo), elapsed_ms=round((time.perf_counter() - start) * 1000, 3),
                  hashes={str(p.relative_to(root)): sha256(p.read_bytes()).hexdigest()
                          for name in ("before", "after") for p in (root / name).rglob("*") if p.is_file()})
    for name in ("inputs.json", "labels.json"):
        report["hashes"][name] = sha256((root / name).read_bytes()).hexdigest()
    save(root / "manifest.json", report)
    print(json.dumps({key: value for key, value in report.items() if key != "hashes"}))


if __name__ == "__main__":
    main()
