"""Проверка 2.7.3 через Store, CLI JSON и реальный stdio. Только одноразовые профили."""
import argparse
import asyncio
from contextlib import closing
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import traceback


TARGET = dict(version="v2", conditions="bench")
DISPUTE = "conflicting_observations"
GOALS = ("note_rank", "score", "one_probe")
REPEATS = 64
CHILD = ("import sys,runpy,pathlib; root=pathlib.Path(sys.argv.pop(1)); sys.path.insert(0,str(root)); "
         "import continuum_next; assert pathlib.Path(continuum_next.__file__).resolve()=="
         "(root/'continuum_next/__init__.py').resolve(); runpy.run_module('continuum_next',run_name='__main__')")


def check(ok, *detail):
    if not ok:
        raise AssertionError(detail)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def logical_state(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        return sha256("\n".join(connection.iterdump()).encode()).hexdigest()


def design(key, signature, cost):
    return dict(kind="experiment", id=key, text=signature, cost=cost, seconds=1, risk=0,
                hypotheses=["a", "b"], outcomes=[dict(id="yes", excludes=["a"]),
                                                dict(id="no", excludes=["b"])], **TARGET)


def binding(task, experiment="scan.b"):
    return dict(task_id=task, experiment=experiment, method="read.b", hit=["yes"], miss=["no"])


class Fixture:
    def __init__(self, repo, root, hit, report):
        from continuum_next import Store

        self.root, self.hit, self.report = root, hit, report
        watch = root / "watch.json"
        channels = []
        for channel in ("primary", "alias", "foreign", "local"):
            env = "stage" if channel == "foreign" else "bench"
            channels.append(dict(kind="file", path=channel, source=channel, conditions=env))
            positive = (channel == "local") or (hit != (channel == "foreign"))
            (root / channel).write_bytes(b"1" if positive else b"0")
        watch.write_bytes(encoded(dict(workspace="lab", sources=channels)))
        self.store = Store(root / "test.db", watch=watch, actor="tester", strict=True)
        self.now = self.start("current", [design("scan.a", "A", 1), design("scan.b", "B", 2)])
        self.old = self.start("donor", [design("scan.b", "B", 2), design("alias", "B", 2)])
        self.policy = dict(workspace="lab", task_id=self.now, scope="service", **TARGET,
                           bindings=[binding(self.now), binding(self.old)])
        self.args = ["-I", "-B", "-X", "utf8", "-c", CHILD, str(repo), "--db", str(self.store.path),
                     "--watch", str(watch)]
        self.revision = 3
        first = self.pair("primary", "b", "scan.b")
        self.write(first)
        for start in range(0, REPEATS, 16):
            self.write([dict(first[1], id=f"sample.{i}") for i in range(start, start + 16)])
        self.write(self.pair("alias", "a", "alias"))
        report.update(task_id=self.now, donor=self.old, initial_policy=self.policy,
                      mcp_argv=[sys.executable, *self.args, "serve"], requests=[], pages=[])

    def start(self, key, plans):
        task = self.store.create_task(key, "Locate fault", "Next", version="v2",
                                      required_conclusions=["b"])["id"]
        self.store.claim_task(task, expected_revision=1)
        claims = [dict(kind="claim", id=h, text=h, scope="service") for h in ("a", "b")]
        self.store.checkpoint_task(task, "Next", "Plans", expected_revision=2, release=False, entries=claims+plans)
        return task

    def fact(self, channel, claim):
        raw = (self.root / channel).read_bytes()
        return dict(kind="evidence", id="proof." + channel, text=claim, claim=claim, source=channel,
                    stance="supports" if raw == b"1" else "contradicts", project_version="v2",
                    conditions="stage" if channel == "foreign" else "bench", sha256=sha256(raw).hexdigest())

    def pair(self, channel, claim, key):
        proof = self.fact(channel, claim)
        yes = (claim == "b") == (proof["stance"] == "supports")
        return [proof, dict(kind="attempt", id="try." + channel, experiment=key, text="Reading",
                            source=channel, hypotheses=["b", "a"], status="observed", seconds=1, cost=2,
                            evidence_id=proof["id"], result="read", outcome="yes" if yes else "no",
                            retry_when="next", **TARGET)]

    def write(self, entries):
        self.revision = self.store.checkpoint_task(self.old, "Next", "Reading", expected_revision=self.revision,
                                                   release=False, entries=entries)["revision"]

    async def compare(self, name, options, *, stale=False):
        from continuum_next.ledger import canonical

        before = logical_state(self.store.path)
        policy = self.root / "policy.json"
        policy.write_bytes(encoded(options["policy"]))
        cmd = [sys.executable, *self.args, "--strict", "--json", "recommend", self.now]
        for key, value in options.items():
            if key == "strict":  # В CLI это глобальный флаг; в MCP — параметр запроса.
                continue
            cmd.append("--" + key.replace("_", "-"))
            if value is not True:
                cmd.append(str(policy if key == "policy" else value))
        record = dict(case=name, argv=cmd, policy_sha256=sha256(policy.read_bytes()).hexdigest(),
                      stale=stale, sqlite_before=before)
        self.report["requests"].append(record)
        try:
            answer = self.store.recommend(self.now, **options)
        except ValueError as exc:
            check(stale and "snapshot" in str(exc), exc)
            record.update(python_error=str(exc))
        else:
            check(not stale, "old pin accepted", name)
        cli = await asyncio.to_thread(subprocess.run, cmd, capture_output=True, timeout=60)
        reply = await self.client.call_tool("continuum_recommend", dict(task_id=self.now, **options))
        record.update(cli_rc=cli.returncode, mcp_error=reply.is_error, sqlite_after=logical_state(self.store.path))
        check(record["sqlite_after"] == before, "read mutated SQLite", name)
        if stale:
            record.update(cli_error=(cli.stdout + cli.stderr).decode(), mcp_message=str(reply.content)[:500])
            check(cli.returncode in (2, 3) and "snapshot" in record["cli_error"].lower(), record)
            check(reply.is_error and "snapshot" in record["mcp_message"].lower(), record)
            return
        check(cli.returncode == 0 and not reply.is_error, cli.stderr, str(reply.content)[:320])
        wire = canonical(answer).encode()
        check(len(wire) <= 24576, len(wire))
        replies = dict(python=answer, cli=json.loads(cli.stdout), mcp=reply.structured_content)
        hashes = {key: sha256(canonical(obj).encode()).hexdigest() for key, obj in replies.items()}
        record.update(bytes=len(wire), hashes=hashes, snapshot=answer["snapshot"], offset=answer["offset"])
        if len(set(hashes.values())) != 1:
            record["differences"] = {field: [str(reply.get(field))[:128] for reply in replies.values()]
                                     for field in set().union(*replies.values())
                                     if any(reply.get(field) != answer.get(field) for reply in replies.values())}
            raise AssertionError(record["differences"])
        return answer

    async def stale(self, name, options, pin):
        for offset in (None, pin["next_offset"]):
            request = dict(options, snapshot=pin["snapshot"])
            if offset is not None:
                request["offset"] = offset
            await self.compare(name, request, stale=True)

    async def pages(self, name, options, *, live_alias=True):
        first = page = await self.compare(name, options)
        check(first["next_offset"] is not None and
              all(row["attempt"] != "try.alias" for row in first["observations"]), name, "alias on first page")
        observations, ranked = [], {}
        while True:
            check(page["snapshot"] == first["snapshot"] and page["recommended"] == first["recommended"], name)
            observations.extend(page["observations"])
            ranked.update({r["id"]: [r["hits"], r["sources"], r["estimate"]] for r in page["ranked"]})
            if page["next_offset"] is None:
                break
            check(page["next_offset"] > page["offset"], name)
            page = await self.compare(name, dict(options, snapshot=first["snapshot"], offset=page["next_offset"]))
        ids = ["try.primary", *(f"sample.{i}" for i in range(REPEATS)), "try.alias"]
        check([r["attempt"] for r in observations] == ids, "lost or repeated attempt", name)
        check(all((r["order"], r["task_id"], r["task_revision"]) == (i, self.old, self.revision)
                  for i, r in enumerate(observations)), name)
        expected = [(False, DISPUTE)] * len(ids) if live_alias else (
            [(False, "duplicate_source")] * REPEATS + [(True, "counted"), (False, "needs_revalidation")])
        rows = [(r["used"], r["reason"]) for r in observations]
        actual = dict(case=name, objective=options["objective"], task_revision=self.revision,
                      snapshot=first["snapshot"], reason=first["reason"], winner=first["recommended"],
                      ranked=ranked, history_effect=first["history_effect"], rows=list(zip(ids, rows)))
        self.report["pages"].append(actual)
        check(rows == expected, name, rows[-2:])
        neutral = [0, 0, "1/2"]
        score = neutral if live_alias else [int(self.hit), 1, "2/3" if self.hit else "1/3"]
        check(ranked == {"scan.a": neutral, "scan.b": score}, actual)
        changed = not live_alias and self.hit and options["objective"] == "note_rank"
        check(not first["verified"] and first["reason"] == "ranked"
              and first["recommended"] == ("scan.b" if changed else "scan.a"), actual)
        check(first["history_effect"] == dict(without_attempts="scan.a", choice_changed=changed,
                                               excluded_by_attempts=[], skipped_as_repeat=[]), actual)
        check(set(first["remaining_hypotheses"]) == {"a", "b"} and not first["excluded_hypotheses"], actual)
        return first

    def reject_delivery(self):
        from continuum_next import ConflictError

        before = logical_state(self.store.path)
        check(not self.store.select(self.now, ["b"], strict=True, **TARGET)["included"], "history allowed select")
        try:
            self.store.finish_task(self.now, "Premature", expected_revision=3, conclusions=["b"], strict=True, **TARGET)
        except ConflictError as exc:
            self.report["rejected_delivery"] = dict(error=str(exc), sqlite=before)
        else:
            raise AssertionError("history allowed delivery")
        check(before == logical_state(self.store.path), "rejected finish changed SQLite")

    async def run(self):
        from mcp import Client, StdioServerParameters

        server = StdioServerParameters(command=sys.executable, args=[*self.args, "serve"])
        async with Client(server, mode="legacy", read_timeout_seconds=60) as self.client:
            opts = dict(objective="note_rank", policy=self.policy, compare_history=True, strict=True, **TARGET)
            before = await self.pages("initial", opts)
            self.write([self.fact("foreign", "a")])
            await self.stale("donor added", opts, before)
            pins = {goal: await self.pages("foreign", dict(opts, objective=goal)) for goal in GOALS}
            current = pins["note_rank"]
            bound = dict(self.policy, bindings=[*self.policy["bindings"], binding(self.old, "alias")])
            await self.stale("map changed", dict(opts, policy=bound), current)
            await self.stale("limit changed", dict(opts, max_cost=2), current)
            alias = self.root / "alias"
            original = alias.read_bytes()
            alias.write_bytes(b"0" if self.hit else b"1")
            await self.stale("watch changed", opts, current)
            await self.pages("watch changed", opts, live_alias=False)
            self.reject_delivery()
            alias.write_bytes(original)
            restored = await self.compare("watch restored", opts)
            check(restored["snapshot"] == current["snapshot"], "restored watch", restored["snapshot"])
            self.write([dict(kind="withdraw", target="proof.foreign", reason="revoke")])
            await self.stale("donor withdrawal", opts, restored)
            after = await self.pages("withdrawn", opts)
            check(len({item["snapshot"] for item in (before, current, after)}) == 3, "snapshot reused")
            check(before["head"] == current["head"] == after["head"], "changed current task")
        rev = self.store.checkpoint_task(self.now, "Next", "Local reading", expected_revision=3, release=False,
                                         entries=self.pair("local", "b", "scan.b"))["revision"]
        check(self.store.select(self.now, ["b"], strict=True, **TARGET)["included"], "missing local proof")
        delivery = self.store.finish_task(self.now, "Local", expected_revision=rev, conclusions=["b"],
                                          strict=True, **TARGET)
        check(delivery["completion"] == "verified", delivery["completion"])
        self.report.update(completion=delivery["completion"], audit=self.store.audit())


async def run(repo, report):
    sys.path.insert(0, str(repo))
    import continuum_next

    check(Path(continuum_next.__file__).resolve() == (repo / "continuum_next/__init__.py").resolve(),
          "wrong package")
    report.update(version=continuum_next.__version__, mcp=version("mcp"), python=sys.version, repo=str(repo),
                  planner_sha256=sha256((repo / "continuum_next/planning_history.py").read_bytes()).hexdigest())
    for sign in ("hit", "miss"):
        with TemporaryDirectory(prefix="cn273-interfaces-") as work:
            report[sign] = {}
            await Fixture(repo, Path(work), sign == "hit", report[sign]).run()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True, help="Дерево исходников либо распакованный wheel")
    options = parser.parse_args()
    report = dict(ok=False)
    try:
        asyncio.run(run(options.repo.resolve(strict=True), report))
        report["ok"] = True
    except Exception:
        traceback.print_exc()
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    return int(not report["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
