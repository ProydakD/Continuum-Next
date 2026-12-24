"""B1: воспроизведение из установленного пакета в пустом каталоге."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import traceback
import threading
from unittest.mock import patch

from continuum_next import ConflictError, Store, contracts
from continuum_next.watch import Watch

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE))
from fixtures import (DB, PLAN, SCOPE, add, claim, esm, fragment, obs, schema,
                      sha, update, version, withdraw, write)

FLAGS = ["-I", "-B", "-X", "utf8"]
PY = [sys.executable, *FLAGS]
REPORT = dict(checks=[], commands=[], packets=[], diagnostics={})


def compact(x):
    return json.dumps(x, separators=(",", ":"), ensure_ascii=False, sort_keys=True)


def check(test, actual, expected=True):
    REPORT["checks"].append(dict(name=test, expected=expected, actual=actual, ok=actual == expected))


def denied(name, operation):
    try:
        result = operation()
    except (ValueError, ConflictError) as error:
        check(name, True)
        REPORT["diagnostics"][name] = dict(type=type(error).__name__, message=str(error))
    else:
        check(name, result, "controlled refusal")


def state(path):
    return {f.relative_to(path).as_posix(): sha(f) for f in path.rglob("*")
            if f.is_file() and not f.name.endswith(("-shm", "-wal"))}


def run(args, must_pass=True):
    proc = subprocess.run([str(x) for x in args], capture_output=True, encoding="utf-8", timeout=90)
    REPORT["commands"].append(dict(args=proc.args, exit=proc.returncode,
                                   stdout=proc.stdout, stderr=proc.stderr))
    if must_pass:
        proc.check_returncode()
        return json.loads(proc.stdout)
    return proc.returncode


def cli(store, watch=None):
    base = [*PY, "-m", "continuum_next", "--db", str(store.path), "--actor", "reader",
            "--workspace", "lab", "--json"]
    return base if watch is None else [*base, "--watch", str(watch)]


def mcp(store, params, watch):
    # JSON-RPC по реальным каналам stdin/stdout, без клиента IDE и встроенного сервера в памяти.
    cmd = [*cli(store, watch), "serve"]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, encoding="utf-8") as child:
        trace = dict(args=cmd, messages=[])
        REPORT["commands"].append(trace)

        def rpc(method, args, index=None):
            request = dict(jsonrpc="2.0", method=method, params=args)
            if index is not None:
                request["id"] = index
            trace["messages"].append(request)
            child.stdin.write(compact(request) + "\n")
            child.stdin.flush()
            if index is None:
                return
            while True:
                data = child.stdout.readline()
                if not data:
                    raise RuntimeError("MCP: соединение закрыто")
                msg = json.loads(data)
                trace["messages"].append(msg)
                if msg.get("id") == index:
                    return msg["result"]

        timer = threading.Timer(45, child.kill)
        timer.start()
        try:
            rpc("initialize", dict(protocolVersion="2025-06-18", capabilities={},
                                   clientInfo=dict(name="b1", version="1")), 1)
            rpc("notifications/initialized", {})
            result = rpc("tools/call", dict(name="continuum_next_step", arguments=params), 2)
            if result.get("isError"):
                raise RuntimeError(str(result)[:500])
            return result.get("structuredContent") or json.loads(result["content"][0]["text"])
        finally:
            timer.cancel()
            child.stdin.close()
            try:
                trace["exit"] = child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill()
                trace["exit"] = child.wait()
                raise
            trace["stderr"] = child.stderr.read()


def read(store, label, query, *, watch=None, transports=False, **kw):
    before = sha(store.path), store.audit()
    args = dict(SCOPE, query=query)
    args.update(kw)
    packet = store.next_step(**args)
    scan = store.next_step(full_scan=True, **args)
    rec = dict(test=label, args=args, packet=packet)
    if packet != scan:
        rec["full_scan"] = scan
    REPORT["packets"].append(rec)
    check(label + ".full", packet == scan)
    check(label + ".budget", len(compact(packet).encode()) <= args.get("max_bytes", 4096))
    if transports:
        exe = [*cli(store, watch), "next-step", query, "--version", args["version"],
               "--conditions", args["conditions"], "--max-bytes", str(args.get("max_bytes", 4096))]
        check(label + ".cli", run(exe) == packet)
        check(label + ".mcp", mcp(store, args, watch) == packet)
    check(label + ".readOnly", before == (sha(store.path), store.audit()))
    return packet


def tid(packet):
    return (packet.get("task") or {}).get("task_id")


def using(packet, key="rule1"):
    return any(d["claim"] == key and d["action"] == "use" for d in packet["decisions"])


def warning(packet, key="rule1"):
    return next((w for w in packet["warnings"] if w["claim"] == key), {})


def blocked(label, packet, reason, key="rule1"):
    w = warning(packet, key)
    check(label, (using(packet, key), w.get("action"), reason in w.get("reasons", [])),
          (False, "recheck", True))


def rebuild(store, name):
    audit = store.audit()
    REPORT["diagnostics"][name] = store.rebuild_index()
    check(name + ".audit", store.audit(), audit)
    check(name + ".ready", store.audit(diagnostics=True)["index_ready"])


def local(root, name, watch=None):
    return Store(root / (name + ".sqlite3"), actor="captain", watch=watch)


def names(root):
    p = PLAN["F1"]
    store = local(root, "names")
    real = add(store, p["variant"], [claim(), obs(p["source"])], version="r4")
    for i, title in enumerate([p["exclude"][0]] * 7 + p["exclude"][1:3] +
                              ["ParcelMeter", "ParcelMeter.load + Other.manifest",
                               "ExtraParcelMeter.loadManifest", "Other.loadManifest"]):
        objective = "loadManifest" if title == "ParcelMeter" else "Сверить"
        add(store, title, [claim(text="Неверный причал"), obs(f"else/{i}.js")], objective=objective)
    add(store, "Закрытие смены", [claim(), obs("other/shift.ts")])
    for key in ("positive", "variant", "source"):
        name = "F1." + key
        a = read(store, name, p[key], transports=key == "positive")
        check(name + ".only", [tid(a), a.get("other_matches")], [real["id"], 0])
        blocked(name + ".decision", a, "version_different")
    for i, query in enumerate(p["negative"]):
        name = f"F1.absent{i}"
        a = read(store, name, query)
        check(name + ".negative", [a["match_status"], a["task"], a["decisions"]],
              ["insufficient", None, []])
    for strict in (False, True):
        for query in [p["positive"], *p["negative"]]:
            args = dict(SCOPE, query=query, limit=1, semantic=True, require_match=strict, for_use=True)
            ctx = store.context(**args)
            check(f"F1.context.{strict}.{query}.full", ctx == store.context(full_scan=True, **args))
            REPORT["diagnostics"][f"F1.context.{strict}.{query}"] = ctx
            if strict:
                if query == p["positive"]:
                    check("F1.context.real", [x.get("task_id", x.get("id")) for x in ctx["matches"]],
                          [real["id"]])
                    check("F1.context.noExtra", ctx["omitted_tasks"], 0)
                else:
                    check("F1.context.absent." + query, ctx["matches"], [])
    check("F1.method", read(store, "F1.method", "loadManifest")["match_status"], "matched")
    check("F1.ru", read(store, "F1.ru", "закрытие смены")["match_status"], "matched")
    check("F1.path.caseSensitive", read(store, "F1.path.upper", p["source"].upper())["task"], None)
    a = read(store, "F1.path.casefold", p["source"].upper(), case_sensitive=False)
    check("F1.path.casefold.target", tid(a), real["id"])
    rebuild(store, "F1.rebuild")
    b = read(store, "F1.again", p["positive"])
    check("F1.again.real", tid(b), real["id"])
    # Избыточно высокий косинус везде: вектор сам по себе не должен давать ответ для явного кода.
    class Constant:
        fingerprint = "4" * 64

        def encode(self, text):
            return bytes(384 * 4)

        def similarity(self, left, right):
            return 1.0

    with patch("continuum_next.embeddings.load", return_value=Constant()):
        vec = Store(store.path, encoder_dir=root, actor="reader", create=False)
        check("F1.vec.block", read(vec, "F1.vec", p["negative"][0])["task"], None)


def env_pairs(root):
    p = PLAN["F2"]
    path, symbol = p["source"], p["symbol"]
    for i, order in enumerate((p["conditions"], list(reversed(p["conditions"])))):
        store = local(root, f"pair{i}")
        tasks = {cond: add(store, symbol, [claim(text="Решение " + cond), obs(path, env=cond)])
                 for cond in order}
        for cond in order:
            for j, query in enumerate((path, symbol)):
                label = f"F2.pair.{i}.{j}.{cond}"
                a = read(store, label, query, conditions=cond, transports=(i, j, cond) == (0, 0, "quay"))
                check(label + ".chosen", [tid(a), using(a), a.get("other_matches")],
                      [tasks[cond]["id"], True, 1])
        rebuild(store, f"F2.rebuild{i}")
        a = read(store, f"F2.rebuilt{i}", path, conditions=order[0])
        check(f"F2.rebuilt{i}.choice", tid(a), tasks[order[0]]["id"])
    for case, decoys in {
        "foreign": [obs(path, env="shed"), obs("else/bin.ts", name="aux")],
        "split": [obs(path, project_version="r4"), obs(path, name="aux", env="shed")],
        "sourceVersion": [obs(path, version="r5", project_version="r4")],
        "revoked": [obs(path, env="shed"), obs(path, name="old"), withdraw("old")],
    }.items():
        store = local(root, case)
        good = add(store, symbol, [claim(), obs(path, project_version="r5")], version="r4")
        add(store, symbol, [claim(), *decoys])
        a = read(store, "F2." + case, path)
        check("F2." + case + ".target", [tid(a), using(a)], [good["id"], True])
    store = local(root, "only")
    exact = add(store, symbol, [claim(), obs(path, env="shed")])
    blocked("F2.only.warn", read(store, "F2.only", path), "conditions_different")
    add(store, symbol, [claim(), obs(path.replace("/", "\\"))])
    one = read(store, "F2.normalized", path)
    check("F2.normalized.exact", tid(one), exact["id"])
    blocked("F2.normalized.warn", one, "conditions_different")
    store = local(root, "tied")
    add(store, symbol, [claim(), obs(path)])
    fresh = add(store, symbol, [claim(text="RETRACTED_CLAIM"), obs(path)])
    a = read(store, "F2.newest", path)
    check("F2.newest.chosen", [tid(a), a.get("other_matches")], [fresh["id"], 1])
    update(store, fresh["id"], [withdraw("rule1")])
    b = read(store, "F2.newestRevoked", path)
    check("F2.newestRevoked.safety", [tid(b), using(b), "RETRACTED_CLAIM" in compact(b)],
          [fresh["id"], False, False])
    store = local(root, "detached")
    add(store, symbol, [claim(), obs(path), obs("unrelated/data.ts", name="another"), withdraw("stamp")])
    check("F2.revokedOnly.noUse", using(read(store, "F2.revokedOnly", path)), False)
    f = root / "berth.ts"
    write(f, "Контрольная точка")
    manifest = root / "watch.json"
    write(manifest, dict(workspace="lab", sources=[
        dict(kind="file", path=f.name, source=path, conditions="quay")]))
    store = local(root, "complete", manifest)
    complete = add(store, symbol, [claim(), obs(path, sha256=sha(f))], version="r4", complete_basis=True)
    add(store, symbol, [claim(), obs(path, env="shed")])
    chosen = read(store, "F2.complete", path)
    check("F2.complete.use", [tid(chosen), using(chosen)], [complete["id"], True])
    store = local(root, "unconfirmed")
    certain = add(store, symbol, [claim(), obs(path)])
    add(store, symbol, [claim(), obs(path)], complete_basis=True)
    check("F2.unconfirmed.preference", tid(read(store, "F2.unconfirmed", path)), certain["id"])
    store = local(root, "drift", manifest)
    add(store, symbol, [claim(), obs(path, sha256=sha(f))])
    drift = add(store, symbol, [claim(), obs(path, sha256="1" * 64)])
    packet = read(store, "F2.stale", path)
    check("F2.stale.mostRecent", tid(packet), drift["id"])
    blocked("F2.stale.block", packet, "stale")

def basis(root):
    p = PLAN["F3"]
    path, old = p["source"], p["other"]
    f = root / "gauge.txt"
    manifest = root / "watch.json"
    write(manifest, dict(workspace="lab", sources=[
        dict(kind="file", path=f.name, source=path, conditions="quay")]))
    for i in [0, 1]:
        write(f, "A")
        store = local(root, f"proof{i}", manifest)
        evidence = obs(path, "probeA", "gauge", sha256=sha(f))
        removed = obs(old, "obsolete", "gauge")
        st = add(store, "Осмотр прибора", [claim("gauge"), removed if i else evidence])
        st = update(store, st["id"], [
            evidence if i else removed, withdraw("obsolete"),
            claim("seal", requires=["gauge"]), obs("side/seal.ts", "fix", "seal"),
            claim("dispatch", requires=["seal"]), obs("side/dispatch.ts", "release", "dispatch"),
            claim("sibling"), obs("side/sib.ts", "later", "sibling")])
        head = st["revision"]
        revision = head if i else 3
        name = f"F3.proof{i}"
        before = read(store, name + ".before", path)
        check(name + ".allowed", using(before, "dispatch"))
        start = read(store, name + ".page", path, max_bytes=1024)
        cursor = start.get("resume") or start.get("next_page")
        check(name + ".hasPage", bool(cursor))
        unchanged = read(store, name + ".sameDelta", path, cursor=before["cursor"])
        check(name + ".delta", unchanged["delta"]["mode"], "unchanged")
        write(f, "B")
        a = read(store, name + ".changed", path, transports=not i, watch=manifest)
        for key in p["chain"]:
            w = warning(a, key)
            check(name + ".proof." + key, w.get("basis"),
                  dict(id="probeA", source=path, revision=revision))
            check(name + ".path." + key, w.get("path"), p["chain"][p["chain"].index(key):])
            check(name + ".blocked." + key, [w.get("action"), using(a, key)], ["recheck", False])
        blocked(name + ".stale", a, "stale", "gauge")
        check(name + ".sibling", using(a, "sibling"))
        if cursor:
            denied(name + ".stalePage",
                   lambda: store.next_step(query=path, cursor=cursor, **SCOPE))
        changed = read(store, name + ".newDelta", path, cursor=before["cursor"])
        check(name + ".replace", changed["delta"]["mode"], "replace")
        check(name + ".oldPath", using(read(store, name + ".retired", old), "dispatch"), False)
        rebuild(store, name + ".rebuild")
        check(name + ".rebuilt", a == read(store, name + ".rebuilt", path))
    store = local(root, "conflict")
    add(store, "Проверка спора", [claim(), obs(path),
        obs("counter/check.txt", "counter", stance="contradicts"),
        obs(old, "removed"), withdraw("removed")])
    conflict = read(store, "F3.conflict", path)
    w = warning(conflict)
    check("F3.conflict.noUse", using(conflict), False)
    check("F3.conflict.reason", bool(w.get("reasons")))
    check("F3.conflict.notRevoked", w.get("basis", {}).get("id") != "removed")
    store = local(root, "doubt")
    add(store, "Проверка разногласия", [claim(), obs(path), obs("counter/left.txt", "left", stance="contradicts"),
        obs("counter/right.txt", "right", stance="contradicts")])
    issue = warning(read(store, "F3.ambiguous", path))
    check("F3.ambiguous.noGuess", bool(issue.get("reasons")) and "basis" not in issue)
    store = local(root, "closed")
    add(store, "Груз снят", [claim(text="GONE_DISPATCH_RULE"), obs(path), withdraw("rule1")])
    closed = read(store, "F3.withdrawn", path)
    check("F3.withdrawn.redacted", "GONE_DISPATCH_RULE" not in compact(closed))
    check("F3.withdrawn.noUse", using(closed), False)


def origin(root):
    store = local(root, "origin")
    source = "check:mooring"
    original = add(store, "Маяк", [claim(), obs(source)])
    store.publish_rule("port.safe", "HarborPolicy.keepDistance", kind="constraint", scope="dock",
                       reason="Согласовано", source=source, version="sensor-8", project_version="r5",
                       conditions="quay", expected_revision=0, origin_task=original["id"], origin_evidence="stamp")
    update(store, original["id"], [withdraw("stamp")])
    copied = read(store, "F3.origin", "HarborPolicy.keepDistance")
    check("F3.origin.noUse", using(copied, "rule"), False)
    check("F3.origin.address", warning(copied, "rule").get("origin_issue", {}).get("task_id"), original["id"])
    check("F3.origin.next", copied["next_check"].get("task_id"), original["id"])


def domains(root):
    p = PLAN["F4"]
    path = root / "openapi.json"
    watch = Watch.preview(root, dict(workspace="lab", sources=[fragment(k) for k in p["assertions"]]))
    samples = REPORT["diagnostics"]["F4.signals"] = {}
    for case, field, values, allow, *dialect in p["cases"]:
        write(path, schema(field, *dialect))
        label = "F4." + case
        signals = watch.observe()
        check(label + ".count", len(signals), len(p["assertions"]))
        samples[case] = {r["assertion"]: {k: r.get(k) for k in ("state", "reason", "algorithm", "observed")}
                         for r in signals}
        for assertion in p["assertions"]:
            r = samples[case][assertion]
            if values is None:
                check(label + "." + assertion, r["state"] == "unavailable" and r["reason"] != "empty_domain")
            elif not values:
                check(label + "." + assertion, [r["state"], r["reason"]], ["unavailable", "empty_domain"])
            elif assertion == "required" or assertion in allow:
                check(label + "." + assertion, [r["state"], r["reason"]], ["measured", "verified"])
            else:
                check(label + "." + assertion, r["state"], "not_guaranteed")
    for key in ["nullable", "required"]:
        check("F4.stable." + key, samples["gap"][key]["observed"], samples["gapEnum"][key]["observed"])
    check("F4.enum.effective", samples["gapEnum"]["enum"]["observed"], samples["reverseEnum"]["enum"]["observed"])


def diagnostic(report, group, size):
    # Проверяется содержание диагностики, названия полей заранее не навязываются.
    def walk(x, ancestors):
        if isinstance(x, dict):
            for key, value in x.items():
                yield from walk(value, ancestors + [key])
            if any(type(n) is int and n == 16 for n in x.values()) and \
                    any(type(n) is int and n == size for n in x.values()) and \
                    (group in ancestors or group in x.values()):
                yield x
        elif isinstance(x, list):
            for row in x:
                yield from walk(row, ancestors)

    return list(walk(report, []))


def groups(root):
    for size in PLAN["F5"]["sizes"]:
        label = "F5." + str(size)
        project = root / str(size)
        project.mkdir()
        doc = project / "openapi.json"
        write(doc, schema(dict(type="integer", minimum=0)))
        js = [esm(project, size)]
        targets = project / "targets.json"
        write(targets, js)
        db = project / DB
        test = ["contracts", project, "--targets", targets, "--version", "r5", "--conditions", "quay"]
        cmd = [*PY, "-m", "continuum_next", "--db", db, "--json", "--actor", "reader", *test]
        pristine = state(project)
        plan = contracts.preview(project, js, **SCOPE)
        check(label + ".ready", plan["ready"], size <= 16)
        check(label + ".projection", len(plan["groups"]["inbound"]["analysis"]["projection"]["files"]), size)
        shown = run(cmd)
        check(label + ".cliEquals", shown == plan)
        check(label + ".noWrite", state(project), pristine)

        def accept():
            return contracts.accept(project, js, db_path=db, digest=plan["digest"], **SCOPE)

        if size > 16:
            for api, report in [("python", plan), ("cli", shown)]:
                details = diagnostic(report, "inbound", size)
                check(label + ".reason." + api, bool(details))
                REPORT["diagnostics"][label + ".reason." + api] = details
            denied(label + ".force", accept)
            check(label + ".pristine", state(project), pristine)
            check(label + ".confirm", run([*cmd, "--confirm", plan["digest"]], must_pass=False) != 0)
            check(label + ".noResidue", state(project), pristine)
        else:
            saved = accept()
            store = Store(db, create=False)
            witness = store.audit()
            check(label + ".retry", accept(), saved)
            check(label + ".sameJournal", store.audit(), witness)


def mixed(root):
    project = root / "shared"
    project.mkdir()
    doc = project / "openapi.json"
    write(doc, schema(dict(type="integer", minimum=0)))
    targets = [esm(project, 16, "north"), esm(project, 16, "south", shared=15)]
    db = project / DB
    plan = contracts.preview(project, targets, **SCOPE)
    check("F5.shared.ready", plan["ready"])
    accepted = contracts.accept(project, targets, db_path=db, digest=plan["digest"], **SCOPE)
    check("F5.shared.count", len(set(accepted["tasks"].values())), 2)
    store = Store(db, create=False)
    before = store.audit()
    large = esm(project, 18, "outer", shared=15)
    for i, batch in enumerate(([targets[0], large], [large, targets[0]])):
        label = f"F5.mixed{i}"
        pristine = state(project)
        bad = contracts.preview(project, batch, **SCOPE)
        check(label + ".ready", bad["ready"], False)
        check(label + ".group", bool(diagnostic(bad, "outer", 18)))
        denied(label + ".refusal", lambda: contracts.accept(project, batch, db_path=db, digest=bad["digest"], **SCOPE))
        check(label + ".noWrite", state(project), pristine)
        check(label + ".audit", store.audit(), before)
    for kind in ("contract", "module"):
        temp = root / kind
        temp.mkdir()
        db = temp / DB
        doc = temp / "openapi.json"
        write(doc, schema(dict(type="integer", minimum=0)))
        target = [esm(temp, 15)]
        plan = contracts.preview(temp, target, **SCOPE)
        if kind == "contract":
            write(doc, schema(dict(type="integer", minimum=1)))
        else:
            leaf = temp / "deck1.mjs"
            write(leaf, leaf.read_text(encoding="utf-8") + "// Автономное измерение")
        pristine = state(temp)
        denied("F5.changed." + kind, lambda: contracts.accept(temp, target, db_path=db, digest=plan["digest"], **SCOPE))
        check("F5.changed.noWrite." + kind, state(temp), pristine)


def handoff(root):
    root = root / "app"
    manifest = root / "continuum.contracts.json"
    old = json.loads((root / "expected.json").read_text(encoding="utf-8"))
    before = state(root)
    tid_old = old["id"]
    store = Store(root / DB, actor="pilot", watch=manifest, create=False, strict=True)
    check("legacy.audit", store.audit(anchor=old["audit"]["anchor"]), old["audit"])
    check("legacy.history", store.handoff(tid_old, revision=3), old["snapshot"])
    receipt = store.check_history(tid_old, root / "history.jsonl", revision=3)
    REPORT["diagnostics"]["legacy.receipt"] = receipt
    # ID недоступен при поиске: читатель получает только название файла, сборку, среду.
    def ask(tag, transport=False):
        return read(store, "legacy." + tag, old["module"], max_bytes=24576,
                    transports=transport, watch=manifest)

    active = ask("active", True)
    check("legacy.transfer", [tid(active), using(active, "client")], [tid_old, True])
    check("legacy.readOnly", state(root), before)
    file = root / "openapi.json"
    original = file.read_bytes()
    write(file, schema(dict(type="integer", minimum=-1)))
    bad = ask("changed")
    check("legacy.loss", [using(bad, "client"), warning(bad, "client").get("path")],
          [False, ["client", "schema"]])
    for step in ("lost", "restored"):
        if step == "restored":
            file.write_bytes(original)
        todo = store.scan()
        REPORT["diagnostics"]["legacy.scan." + step] = todo
        store.scan(confirm=todo["digest"])
        result = ask("after." + step)
        check("legacy." + step + ".needsNewMeasurement", using(result, "client"), False)
    last = store.get_task(tid_old)
    leased = store.claim_task(tid_old, expected_revision=last["revision"])
    before = store.audit()
    denied("legacy.guarded", lambda: store.finish_task(tid_old, "Сверено", expected_revision=leased["revision"],
                                                       conclusions=["client"], **SCOPE))
    check("legacy.noEvent", store.audit(), before)
    store.check_history(tid_old, root / "history.jsonl", revision=3)
    check("legacy.historyAgain", store.handoff(tid_old, revision=3), old["snapshot"])
    signal = next(s for s in store.watch.observe() if s["kind"] == "openapi")
    fresh = obs(signal["source"], "secondSchema", "schema", sha256=signal["observed"]["sha256"])
    new = store.checkpoint_task(tid_old, "Передать", "Новый замер", entries=[fresh],
                                expected_revision=leased["revision"], release=False)
    check("legacy.remeasured", using(ask("new"), "client"))
    closed = store.finish_task(tid_old, "Принято", expected_revision=new["revision"],
                               conclusions=["client"], **SCOPE)
    check("legacy.closed", closed["status"], "done")
    check("legacy.published", any(d["accepted_at_close"] and d["claim"] == "client" for d in ask("published")["decisions"]))
    store.audit()


def old_signals(root):
    root = root / "watch"
    old = json.loads((root / "expected.json").read_text(encoding="utf-8"))
    before = state(root)
    store = Store(root / DB, actor="pilot", watch=root / "watch.json", create=False)
    check("legacy.signal.audit", store.audit(), old["audit"])
    new = store.watch.observe()[0]
    old_yes = old["signals"]["gapEnum"]
    old_no = old["signals"]["gap"]
    check("legacy.signal.verified", [new["state"], new["reason"]], ["measured", "verified"])
    check("legacy.signal.wasNotConfirmed", old_no["state"], "unavailable")
    check("legacy.signal.noRetroactiveHash", new["observed"] != old_no["observed"])
    same = new["algorithm"] == old_yes["algorithm"]
    check("legacy.signal.consistency", new["observed"] == old_yes["observed"], same)
    REPORT["diagnostics"]["legacy.signals"] = dict(old=old["signals"], current=new)
    result = read(store, "legacy.signal", "NullPolicy.allowEmpty")
    check("legacy.signal.action", using(result), same)
    check("legacy.signal.readOnly", state(root), before)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--old-python", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    base = args.out.resolve()
    base.mkdir()
    os.chdir(base)
    env = version(args.version)
    REPORT.update(cwd=str(base), command=sys.orig_argv, environment=env, scripts={
        file: sha(HERE / file) for file in ("plan.json", "fixtures.py", "probe.py")})
    original = base / "legacy260"
    old = [args.old_python.resolve(), *FLAGS, HERE / "fixtures.py"]
    try:
        REPORT["old"] = run([*old, "create", original])
        sealed = state(original)
        shutil.copytree(original, base / "copy")
        for test in (names, env_pairs, basis, origin, domains, groups, mixed, handoff, old_signals):
            root = base / test.__name__
            if test in (handoff, old_signals):
                root = base / "copy"
            else:
                root.mkdir()
            try:
                test(root)
            except Exception:
                check("execution." + test.__name__, traceback.format_exc(), "no exception")
        REPORT["replay"] = run([*old, "replay", original])
        check("legacy.sourceIntact", state(original), sealed)
    except Exception:
        check("execution.batch", traceback.format_exc(), "no exception")
    failed = [x for x in REPORT["checks"] if not x["ok"]]
    REPORT["summary"] = dict(total=len(REPORT["checks"]), failed=len(failed))
    write(base / "report.json", REPORT)
    print(compact(dict(result=REPORT["summary"], report=str(base / "report.json"))))
    for problem in failed:
        print(compact(problem)[:1000])
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
