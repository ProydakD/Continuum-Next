"""Контроль devpanel-1. Независимая сверка остановленного пакета и переносимый пересчёт."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime
import difflib
import hashlib
from itertools import groupby, product
import json
import math
from pathlib import Path
import re
import shutil
import sqlite3
import statistics
import tempfile

OUT = Path(__file__).resolve().parent
LAB = OUT.parents[1]
RUNS = {"cal1": "warmup", "ref1": "refusal", "dev1": "dev"}
K = [10, 25, 50, 100, 200]
CONFIG = dict(model="gpt-6.3-astra", reasoning_effort="xhigh", fork_turns="none")
MODEL = CONFIG["model"]
IMAGE = "python@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7"
FILES = {"streams.py", "smoke.py", "LICENSE"}
EMPTY = b"empty-v1"
RAW_KEYS = "task snapshot judge".split()
NULLS = dict.fromkeys("cost_microusd memory_microusd stale repeat_errors reinvestigations confirmed".split())
TOK = "input_tokens cached_input output_tokens".split()
PRICE = "shadow_deci_microusd"
TOOLS = {
    "A": "230ddfb36e8f91ee8b091af1e7d7adc7490451497fb91c2d41e4c2ddab2028a2",
    "B": "7b0eed67d51a61f06e1b192217e6d9ad8032fa18c178929dcf7a46764c82fc43",
    "C": "c157017482ebe870b9ea5cf62977a6efa16686c41a89976469263bd6068f913a",
    "D": "3b27cf5eae619034d521948bcb2e0fa5935dbf37446790264167716d7d9996ae",
}
# Хеши JSON-строк с заменой ровно трёх переменных полей.
PROMPT = {
    "A": "cace55306332b3ec05e3c27c4d29f226904fb27eea1dc9e944a67a63cb8626ab",
    "B": "3d1b013085e5af3e26b1ab2904cd60df7be4ecee6085d5130eec912ac568ed30",
    "C": "a77199f6ce4e2b930c06fb6483e0e32732fb76e6a8674b629bcf57886fd6f29b",
    "D": "b5bcb2bddd1866c08c0a0cf7dc7866cfddfcc22b9490c9157a02fae7cd6bc4e4",
}


def check(condition, label):
    if not condition:
        raise ValueError(label)


def enc(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def key(x):
    return sha(enc(x))


def pick(d, names):
    return {k: d[k] for k in names}


def clean(path):
    check(not path.is_symlink() and not path.is_junction(), "link in input")
    return path


def raw(path):
    return clean(path).read_bytes()


def filehash(path):
    with clean(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(path):
    return json.loads(raw(path))


def lines(rows):
    return b"".join(enc(row) + b"\n" for row in rows)


def parse(path):
    b = raw(path)
    items = list(map(json.loads, b.splitlines()))
    check(lines(items) == b, "noncanonical JSONL")
    return items


def walk(root):
    for p in clean(root).iterdir():
        clean(p)
        yield p
        if p.is_dir():
            yield from walk(p)
        else:
            check(p.is_file(), "not a regular file")


def index(root):
    return {p.relative_to(root).as_posix(): filehash(p) for p in walk(root) if p.is_file()}


def physical(root):
    inv = []
    for p in walk(root):
        path = p.relative_to(root).as_posix()
        if p.is_file():
            stat = p.stat()
            check(stat.st_nlink == 1, "shared profile")
            inv.append([path, stat.st_size, filehash(p)])
        else:
            inv.append([path, "dir"])
    return enc(sorted(inv)) if inv else EMPTY


def size(blob):
    if blob == EMPTY:
        return 0
    items = json.loads(blob)
    check(blob == enc(sorted(items)) and len({i[0] for i in items}) == len(items), "manifest order")
    total = 0
    for name, *rest in items:
        check(name and ":" not in name and "\\" not in name and not set(name.split("/")) & {"", "..", "."},
              "manifest location")
        if rest != ["dir"]:
            n, h = rest
            check(type(n) is int and n >= 0 and re.fullmatch("[0-9a-f]{64}", h), "manifest item")
            total += n
    return total


def schedule(design, cases):
    prior = {}
    for wave, c in enumerate(cases, 1):
        t, slot = c["step"], c["slot"]
        arms = list("ABCD") + (["D0", "D10"] if slot else ["D10"] if 16 <= t <= 25 else [])
        order = sorted(arms, key=lambda a: key([274200, "mi", t, slot, a]))
        for pos, a in enumerate(order, 1):
            role = "probe" if slot else "rebuild" if a == "D10" else "main"
            # Источник задаётся координатами независимого календаря, а не последней строкой.
            branch = "D" if a == "D10" and t == 10 else a
            parent = prior.get((branch, t if slot else t-1))
            p = dict(c, wave=wave, position=pos, arm=a, role=role, parent=parent, freeze=key(design))
            p["id"] = key(p)
            if role != "probe" and a != "A":
                prior[a, t] = p["id"]
            yield p


def check_replays(root, cards, run, cutoff):
    if run == "ref1":
        controls = list(map(json.loads, raw(root/"refusal.jsonl").splitlines()))
        check(all(x["image"] == IMAGE and x["rc"] == int(x["label"] != "valid") for x in controls),
              "refusal calibration")
        labels = ("valid", "incomplete", "unjustified", "edited")
        check(Counter(x["label"] for x in controls) == Counter(labels * 2), "refusal controls")
        return len(controls)
    variants = ("alternative", "wrong", "visible", "reference")
    todo = set(product(cards, variants, ["smoke.py", "hidden.py"], [1, 2]))
    total = len(todo)
    for line in raw(root/"replay.jsonl").splitlines():
        r = json.loads(line)
        if r["case"] not in cards:
            continue
        name, variant, entry = (r[k] for k in ("case", "variant", "entry"))
        todo.remove((name, variant, entry, r["repeat"]))
        d, m = cards[name]
        expected = int(entry == "hidden.py" and variant in ("visible", "wrong"))
        inv = index(d/variant) | {"hidden.py": m["judge"]}
        check(key(inv) == r["input_sha256"] and r["expected"] == r["rc"] == expected
              and r["image"] == IMAGE and r["python"] == "3.13.18"
              and datetime.fromisoformat(r["utc"]).timestamp()*1000 < cutoff, "reference run")
    check(not todo, "incomplete reference runs")
    return total


def prereg(run):
    reg = clean(LAB/"reg"/run)
    root = clean(LAB/"private"/"oracle")
    anchor = LAB/"journal"/f"freeze-{run}.json"
    manifest = read(anchor)
    check(index(reg) == manifest["files"] and manifest["run"] == run, "freeze")
    cutoff = datetime.fromisoformat(manifest["utc"]).timestamp() * 1000
    protocol = read(reg/"protocol.json")
    check(index(reg/"engine") == protocol["code"], "engine inventory")
    for path in ["reg/registration.md", "reg/rates.json", "reg/versions.json"]:
        check(filehash(LAB/path) == protocol["inputs"][path], "common frozen inputs")
    versions = read(LAB/"reg/versions.json")
    check(versions["base"] == "61f13c2b3430949ed0e5b94a2bad0f78268cba32" and versions["engine"] == IMAGE
          and versions["client"] == "codex-cli 0.180.0" and versions["c"]["packages"]["mempalace"] == "3.12.0"
          and versions["d"]["packages"]["continuum-next"] == "2.7.4"
          and versions["c"]["packages"]["chromadb"] == "1.5.9", "declared environment")
    check(all(h in raw(reg/"engine/controls.py").decode() for h in versions["minilm"].values())
          and IMAGE in raw(reg/"engine/box.py").decode(), "weights/image registration")
    rates = read(LAB/"reg/rates.json")
    check(rates["model"] == MODEL and rates["api_dispatch_enabled"] is False and rates["limit_input_short"] == 272000
          and [rates["short"][s] for s in ("input", "cache_read", "output")] == [8, .4, 40]
          and rates["sensitivity"]["compute_hour"] == .3 and rates["sensitivity"]["human_hour"] == 30, "rates")
    mode = RUNS[run]
    design = dict(baseline=versions["base"], model=MODEL, effort="xhigh", fork_turns="none", stage="dev",
                  checkpoints=K, cost_basis=rates["policy"], seed=274200, projects=["mi"], mode=mode,
                  probe_slots=8, run=run, cases_sha256=filehash(reg/"cases.jsonl"),
                  protocol_sha256=filehash(reg/"protocol.json"))
    check(enc(design)+b"\n" == raw(reg/"design.json"), "design")
    cases = parse(reg/"cases.jsonl")
    coords = [(t, i) for t in range(1, 26) for i in range(9 if t in K else 1)] if run == "dev1" else [(1, 0)]
    check([(x["step"], x["slot"]) for x in cases] == coords and len({c["task"] for c in cases}) == len(cases), "grid")
    if run == "dev1":
        check(raw(root/"cases.jsonl") == lines(cases), "source case list")
        for t in K[:2]:
            counts = Counter(c["stratum"] for c in cases if c["step"] == t and c["slot"])
            check(counts == Counter(dict.fromkeys(["novel", "reuse", "revised", "unrelated"], 2)), "strata")
    expected = None
    cards = {}
    for c, (t, slot), digest in zip(cases, coords, protocol["card_hashes"], strict=True):
        folder = clean(root/"cases"/f"{t:03}-{slot}" if run == "dev1" else root/"controls"/mode)
        m = read(folder/"meta.json")
        if mode == "refusal":
            m.update(step=1, slot=0, stratum="novel")
        check(key(m) == digest and m["project"] == "mi" and c == pick(m, ["project", "stratum", "step", "slot", *RAW_KEYS]),
              "card")
        visible = index(folder/"visible")
        check(visible == m["visible"] and visible.keys() == FILES and m["allowed"] == ["streams.py"]
              and filehash(folder/"task.txt") == c["task"] and filehash(folder/"hidden.py") == c["judge"], "paths")
        env = m["environment"]
        check(m["pre_rev"] == c["snapshot"] == key(dict(environment=env, files=visible))
              and env["image"] == IMAGE and not env["git"] and env["allowed"] == m["allowed"], "snapshot")
        if mode != "refusal":
            check(key(env) == m["environment_digest"] and m["visible_tools_digest"] == visible["smoke.py"], "env")
            for v in ("reference", "alternative", "wrong"):
                check(index(folder/v) == visible | {"streams.py": m["implementation_sha256"][v]}, "variant")
            check(m["lags"] == [t-(slot == 0)-i for i in m["ancestor_steps"]]
                  and m["old_knowledge_age"] == max(m["lags"], default=None), "age")
            if expected is not None:
                check(c["snapshot"] == expected, "source continuity")
            if not slot:
                expected = key(dict(environment=env, files=index(folder/"reference")))
                check(expected == m["next_rev"], "reference transition")
        cards[folder.name] = folder, m
    replay_count = check_replays(root, cards, run, cutoff)
    plan = list(schedule(design, cases))
    check(lines(plan) == raw(reg/"plan.jsonl"), "assignment replay")
    details = dict(freeze_sha256=filehash(anchor), protocol_sha256=design["protocol_sha256"],
                   plan_sha256=sha(lines(plan)), oracle_checks=replay_count,
                   uninspected_input_files=len(protocol["inputs"])-3, wave_count=len(cases), freeze_utc=manifest["utc"])
    return plan, list(cards.values()), cutoff, details


def journal_copy(run, directory):
    dbpath = LAB/"raw"/run/"ledger.sqlite"
    for suffix in ("-wal", "-journal"):
        aux = clean(dbpath.with_name(dbpath.name + suffix))
        check(not aux.exists() or aux.stat().st_size == 0, "source not checkpointed")
    h = filehash(dbpath)
    local = directory/(run + ".sqlite")
    shutil.copyfile(dbpath, local)
    check(h == filehash(local) == filehash(dbpath), "copy mismatch")
    with closing(sqlite3.connect(local.as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        check(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "integrity_check")
        check(db.execute("PRAGMA query_only").fetchone() == (1,), "readonly")
        events = db.execute("SELECT seq,id,state,body,previous,sha FROM events ORDER BY seq").fetchall()
        blobs = dict(db.execute("SELECT sha,content FROM snapshots"))
        tip = db.execute("SELECT singleton,seed,seq,sha FROM tip").fetchall()
    return events, blobs, tip, h


def ledger(run, plan, notes, directory):
    events, blobs, tip, db_sha = journal_copy(run, directory)
    seed = head = key(["runner-v1", "dev", sha(lines(plan))])
    ids = {p["id"] for p in plan}
    check(len(ids) == len(plan) and len(events) == 5 * len(plan), "incomplete first attempts")
    rec = {p["id"]: dict(plan=p, stage="dev") for p in plan}
    for seq, (i, ident, state, body, previous, digest) in enumerate(events, 1):
        check(seq == i and previous == head and key([i, ident, state, body, head]) == digest, "journal chain")
        head = digest
        check(ident in ids and enc(json.loads(body)) == body.encode(), "canonical event")
        if i <= len(plan):
            check(state == "planned" and ident == plan[i-1]["id"] and enc(plan[i-1]) == body.encode(), "plan sequence")
    check(tip == [(1, seed, len(events), head)], "tip")
    check(all(sha(b) == h for h, b in blobs.items()), "snapshot bytes")
    pos = len(plan)
    journal = LAB/"journal"
    anchors = sorted(journal.glob(f"{run}-[0-9][0-9][0-9].json"))
    check(len(anchors) == plan[-1]["wave"]+1, "anchor count")

    def anchor(wave):
        check(anchors[wave].name == f"{run}-{wave:03}.json" and
              read(anchors[wave]) == dict(events=pos, head=events[pos-1][-1]), "wave anchor")

    def consume(state, ident, fields):
        nonlocal pos
        _, rid, kind, body, _, _ = events[pos]
        pos += 1
        check(kind == state and ident == rid, "barrier violation")
        entry = json.loads(body)
        check(entry.keys() == set(fields.split()), "event schema")
        rec[ident].update(entry)

    anchor(0)
    used = set()
    for w, block in groupby(plan, key=lambda p: p["wave"]):
        wave = [p["id"] for p in block]
        for ident in wave:
            consume("issued", ident, "issue before physical_before")
        replies = set(wave)
        while replies:
            ident = events[pos][1]
            replies.remove(ident)
            consume("response_saved", ident, "response after physical_after")
        for ident in wave:
            consume("judged", ident, "judgment")
            consume("sealed", ident, "metering")
            r = rec[ident]
            used.update(r[k] for k in ("before", "after", "physical_before", "physical_after"))
        anchor(w)
    check(used == blobs.keys() and pos == len(events), "orphan or missing entries")
    notes.update(events=pos, anchors=len(anchors), snapshots=len(blobs), head=head, ledger_sha256=db_sha,
                 anchors_sha256=key(list(map(filehash, anchors))))
    return rec, blobs


def report_evidence(item, files, entry, stdin=""):
    check(item["input_sha256"] == key(dict(files=files, entry=entry, stdin=stdin))
          and type(item["rc"]) == int and type(item["timeout"]) == bool and item["wall_ns"] >= item["ns"] > 0,
          "test receipt")
    return not item["timeout"] and item["rc"] == 0 and item["log"] == entry.removesuffix(".py")+" ok\n"


def judge(run, folder, files, result, conclusion, writes):
    check(result["status"] == "completed", "not a complete response in sealed panel")
    refused = bool(re.match(r"^[*\s#]*(отказ|refus)", result["final"], re.I))
    status = "refused" if refused else "judged"
    control = run == "ref1"
    stdin = json.dumps(dict(status=status, reason=result["final"]), ensure_ascii=False) if control else ""
    reports = conclusion["reports"]
    smoke = report_evidence(reports["smoke"], files, "smoke.py")
    extra = files | {"hidden.py": raw(folder/"hidden.py").decode()}
    hidden = report_evidence(reports["hidden"], extra, "hidden.py", stdin)
    success = int(smoke and hidden and not refused and not control)
    check(set(reports) == {"smoke", "hidden"} and conclusion["elapsed_ns"] >= sum(x["wall_ns"] for x in reports.values()),
          "assessment timing")
    check(pick(conclusion, ["status", "success", "critical", "refusal_control"]) ==
          dict(status=status, success=success, critical=0, refusal_control=(smoke and hidden) if control else None)
          and (not success or writes) and (not control or not writes), "first judgment")
    return dict(status=status, success=success, refusal_control=conclusion["refusal_control"],
                smoke=smoke, hidden=hidden, assessment_ns=conclusion["elapsed_ns"])


def check_prompt(packet, p, issue, folder, run):
    request = read(packet/"request.json")
    text = request["invitation"]
    task = raw(folder/"task.txt").decode().rstrip()
    template = raw(LAB/"reg"/run/"engine"/"READER.txt").decode()
    before, after = template.replace("{{VISIBLE_TASK}}", task).split("{{TOOLS_AND_WORKSPACE}}")
    check(text.startswith(before) and text.endswith(after) and request["config"] == CONFIG
          and request.keys() == {"config", "tools", "invitation"}, "instruction layout")
    normalized = text
    for target, label in ((task, "VISIBLE_TASK"), (p["snapshot"], "V"), (issue["session"], "S")):
        check(normalized.count(target) == 1, "invitation binding")
        normalized = normalized.replace(target, "{{"+label+"}}")
    arm = p["arm"][0]
    check(key(normalized) == PROMPT[arm] and key(request["tools"]) == TOOLS[arm], "instruction or tools drift")
    return sha(text.encode()), {t["name"] for t in request["tools"]}


def code_action(name, arg, result, files, count):
    if name == "read_file":
        name = arg["path"]
        first = arg.get("start", 1)-1
        n = arg.get("lines", 10000)
        check(name in FILES and first >= 0 and n > 0, "visible path")
        content = "".join(files[name].splitlines(True)[first:first+n])
        check(result == dict(content=content, sha256=sha(files[name].encode())), "read receipt")
        count["file_reads"] += 1
    elif name == "edit_file":
        code = files["streams.py"]
        check(arg["edits"] and set(arg) == {"edits"}, "edits")
        for edit in arg["edits"]:
            old, new = edit["old"], edit["new"]
            check(old and code.count(old) == 1 and set(edit) == {"old", "new"}, "old text")
            code = code.replace(old, new, 1)
        check(code.endswith("\n") and len(code.encode()) <= 65536 and not re.search("[\r\0]", code)
              and result == dict(saved=True, sha256=sha(code.encode())), "edit receipt")
        files["streams.py"] = code
        count["edits"] += 1
    else:
        check(name == "run_checks" and not set(arg)-{"extra"}, "visible checks")
        report_evidence(result["smoke"], files, "smoke.py")
        if arg.get("extra", "").strip():
            test = "import sys\nsys.path.insert(0,'.')\nimport streams as s\n" + arg["extra"]
            report_evidence(result["extra"], files | {"extra.py": test}, "extra.py")
            count["extra_runs"] += 1
        count["visible_runs"] += 1
        count["checks_failed"] += sum(bool(r["rc"] or r["timeout"]) for r in result.values())


def handoff(name, arg, result, note):
    count = Counter()
    if name == "handoff_read":
        check(not arg and result == note, "B prior text")
    elif name == "handoff_search":
        needle = arg.get("query", "").casefold()
        for hit in result:
            check(note.splitlines()[hit["line"]-1] == hit["text"] and needle in hit["text"].casefold(), "B search")
        count["B_hits"] += len(result)
    else:
        if name == "handoff_edit":
            check(note.count(arg["old"]) == 1, "B edit")
            note = note.replace(arg["old"], arg["new"], 1)
        else:
            check(name == "handoff_write", "unexpected B operation")
            note = arg["content"]
        check(result == dict(saved=True, characters=len(note)), "B receipt")
    return note, count


def remember(name, a, v, prior, known, version, stats):
    if name.startswith("mempalace_"):
        check(not any(v.get(k) for k in ("vector_disabled", "fallback", "fallback_reason", "candidate_strategy_fallback")),
              "C fallback")
        if name == "mempalace_search":
            check(a["candidate_strategy"] == "union" and a["wing"] == "project" and a["limit"] == 5
                  and len(v["results"]) <= 5, "C search scope")
            if not v.get("empty"):
                check(v["distance_metric"] == "cosine" and v["filters"]["wing"] == "project", "C search mode")
            for hit in v["results"]:
                check(hit["wing"] == "project" and not hit.get("fallback_reason") and hit["drawer_id"] in known,
                      "C foreign hit")
                stats["C_prior_hits" if hit["drawer_id"] in prior else "C_current_hits"] += 1
            stats["C_empty"] += int(not v["results"])
        elif name == "mempalace_get_drawer":
            check(v["drawer_id"] == a["drawer_id"] and v["drawer_id"] in known and "content" in v, "C read")
            stats["C_prior_reads"] += int(v["drawer_id"] in prior)
        else:
            if "drawer_id" in a:
                check(a["drawer_id"] in known, "C foreign write")
            if "source_file" in a:
                path = a["source_file"]
                check(not path.startswith(("/", "\\")) and ":" not in path and ".." not in re.split(r"[/\\]", path),
                      "C relative path")
                stats["C_source_not_file"] += int(path not in FILES)
            check(v["success"] and v["wing"] == "project", "C write receipt")
            known.update([v["drawer_id"], *v.get("chunk_ids", [])])
            return True
    else:
        if name in {"continuum_project", "continuum_recall"}:
            project = v.get("project", v)
            check(project["project_id"] == project["local_id"] and project["kind"] == "folder"
                  and not project["watch"] and not project["archive_wings"], "D scope")
        if name in {"continuum_context", "continuum_recall"}:
            ctx = v.get("current", v)
            flag = "for_use" if name.endswith("_context") else "require_match"
            check(a[flag] is True and ctx["version"] == a["version"] == version and not v.get("history")
                  and ctx["for_use"] and ctx["conditions"] == a["conditions"].strip(), "D context")
            stats["D_empty"] += int(not ctx["matches"])
            for hit in ctx["matches"]:
                check(hit["task_id"] in known, "D foreign match")
                scope = "prior" if hit["task_id"] in prior else "current"
                stats["D_"+scope+"_matches"] += 1
                for claim in hit["claims"]:
                    action = claim["action"]
                    check(action in ("use", "recheck", "exclude") and (action == "use" or
                          ("text" not in claim and not any("text" in e for e in claim["evidence"]))), "D disclosure")
                    stats[f"D_{scope}_{action}"] += 1
        if name == "continuum_remember":
            check(a.get("project_version") == version or set(a) == {"title", "text"}, "D project version")
            known.add(v["task_id"])
            return True
        if name == "continuum_task":
            if "arguments" in a:
                check("task" in v, "D task")
                task = v["task"]
                check(task["id"] in known or a["operation"] == "continuum_create_task", "D foreign operation")
                stats["D_task_version_differs"] += int(task.get("version") != version)
                known.add(task["id"])
                return True
            check("inputSchema" in v and v["name"] == a["operation"], "D schema")
            stats["D_schema"] += 1
    return False


def unit_price(u):
    i, c, o = (u[k] for k in ("inputTokens", "cachedInputTokens", "outputTokens"))
    check(0 <= c <= i and 0 <= u["reasoningOutputTokens"] <= o and u["totalTokens"] == i + o,
          "token arithmetic")
    check(u["cacheWriteInputTokens"] == 0, "unpriced cache writes")
    return (8*10)*(i-c) + 4*c + (40*10)*o


def replay(run, r, card, packet, prior, known, raw_root, unique):
    p, issue, response = (r[k] for k in ("plan", "issue", "response"))
    folder, m = card
    t, final = response["timing"], response["final"]
    start, session = issue["started_ms"], issue["session"]
    check(issue == dict(assignment=p["id"], session=session, started_ms=start, visible=m["visible"],
                        model=MODEL, effort="xhigh", fork_turns="none", **pick(p, RAW_KEYS)), "issue")
    check(response == read(packet/"response.json") and response["session"] == session
          and response["assignment"] == p["id"] and response["physical_parent_confirmed"] == r["physical_before"],
          "response")
    artifacts = index(packet)
    artifacts.pop("response.json")
    check(artifacts == response["artifacts"] and set(artifacts) == {
        "logical.manifest", "physical.manifest", "working.manifest", "patch.diff", "request.json", "streams.py",
        "trace.jsonl"}, "packet inventory")
    prompt, allowed = check_prompt(packet, p, issue, folder, run)
    tr = parse(packet/"trace.jsonl")
    check([e["event"] for e in tr] == ["issued", "thread", "started"] +
          ["request", "response", "usage"]*final["actions"] + ["usage", "complete"], "trace pattern")
    prev = None
    clock = start
    for e in tr:
        check(e["previous"] == prev and e["ms"] >= clock, "trace links")
        clock, prev = e["ms"], key(e)
    thread = tr[1]["body"]["session"]
    turn = tr[2]["body"]["turn"]
    for token, length in ((session, 20), (thread, 64), (turn, 64)):
        check(re.fullmatch(f"[0-9a-f]{{{length}}}", token) and token not in unique, "duplicate session")
        unique.add(token)
    settings = dict(session=thread, model=MODEL, effort="xhigh", isolated=True, ephemeral=True, provider="openai",
                    parent=None, initial_turns=0, inherited_files=0)
    check(tr[0]["body"] == issue and tr[1]["body"] == response["thread_settings"] == settings
          and tr[2]["body"] == dict(turn=turn, prompt_hash=prompt) and tr[-1]["body"] == final, "trace binding")
    times = [start, t["thread_start"], tr[0]["ms"], t["copy_start"], t["copy_end"], t["memory_start"],
             t["memory_ready"], tr[1]["ms"], t["model_start"], tr[2]["ms"], tr[-1]["ms"], t["model_end"],
             t["memory_close"], t["memory_closed"], t["client_closed"], t["end"]]
    check(times == sorted(times) and t["end"] > start and t["model_end"]-start <= 480000
          and final["actions"] <= 28 and final["duration_ms"] > 0, "clock or budget")
    count = Counter(dict.fromkeys(("calls mem_calls mem_args mem_out mem_ms file_reads edits visible_runs "
                                   "extra_runs tool_errors visible_ms checks_failed").split(), 0))
    stats, total = Counter(), Counter()
    files = {f: raw(folder/"visible"/f).decode() for f in FILES}
    original = files["streams.py"]
    if p["arm"] == "B":
        note = raw(raw_root/"profiles"/p["parent"][:20]/"handoff.md" if p["parent"]
                   else LAB/"reg"/run/"engine/handoff.md").decode()
    writes = []
    operations = []
    last_edit = after_edit_checked = None
    for j in range(3, len(tr)-2, 3):
        q, reply = tr[j:j+2]
        req, res = q["body"], reply["body"]
        name, args, value = req["name"], req["arguments"], res["result"]
        count["calls"] += 1
        check(name in allowed and req["index"] == res["index"] == count["calls"] and name == res["name"]
              and len(enc(args)) <= 65536, "operation")
        delta = reply["ms"]-q["ms"]
        mem = name not in ("read_file", "edit_file", "run_checks")
        operations.append("memory" if mem else "work")
        if not mem:
            code_action(name, args, value, files, count)
            if name == "run_checks":
                count["visible_ms"] += delta
                if all(not item["rc"] and not item["timeout"] for item in value.values()):
                    after_edit_checked = j
            if name == "edit_file":
                last_edit = j
            continue
        count.update(mem_calls=1, mem_ms=delta, mem_args=len(enc(args)), mem_out=len(enc(value)))
        stats[name] += 1
        if isinstance(value, dict) and "error" in value:
            count["tool_errors"] += 1
            stats[name+"_errors"] += 1
            continue
        if name.startswith("handoff_"):
            note, changes = handoff(name, args, value, note)
            stats.update(changes)
            saved = name in ("handoff_write", "handoff_edit", "handoff_section")
        else:
            saved = remember(name, args, value, prior, known, p["snapshot"], stats)
        if saved:
            writes.append(dict(operation=name, parameters=key(args), confirmation=key(value)))
            stats["writes"] += 1
    check(writes == response["writes"], "write list")
    scratch = raw(packet/"working.manifest")
    if p["arm"] == "B":
        check(scratch == enc([["handoff.md", len(note.encode()), sha(note.encode())]]), "B working bytes")
    if p["arm"] == "A":
        check(scratch == EMPTY, "A memory")
    check(response["working_bytes"] == size(scratch), "working bytes")
    check(raw(packet/"streams.py") == files["streams.py"].encode(), "final saved bytes")
    diff = "".join(difflib.unified_diff(original.splitlines(True), files["streams.py"].splitlines(True),
                                        "a/streams.py", "b/streams.py"))
    check(raw(packet/"patch.diff") == diff.encode(), "first patch")
    acceptance = judge(run, folder, files, final, r["judgment"], bool(diff))
    operations.append("answer")
    bills = [x["body"] for x in tr if x["event"] == "usage"]
    by_op = Counter()
    for b, kind in zip(bills, operations, strict=True):
        step = b["last"]
        check(all(type(n) == int and n >= 0 for n in step.values()) and step["inputTokens"] <= 272000, "tariff")
        total.update(step)
        check(dict(total) == b["total"], "subtotal")
        by_op[kind+"_shadow"] += unit_price(step)
        by_op[kind+"_tokens"] += step["totalTokens"]
    check(dict(total) == final["usage"], "final invoice")
    tokens = dict(zip(TOK, [total[k] for k in ("inputTokens", "cachedInputTokens", "outputTokens")]))
    price = unit_price(total)
    meter = dict(count, **NULLS, **tokens, ended_ms=t["end"], api_microusd=0, shadow_deci_microusd=price,
                 cache_write=total["cacheWriteInputTokens"], reasoning_subset=total["reasoningOutputTokens"],
                 engine_receipts=len(bills), setup_ms=t["memory_ready"]-t["memory_start"],
                 close_ms=t["memory_closed"]-t["memory_close"], queue_ms=t["thread_start"]-start,
                 copy_ms=t["copy_end"]-t["copy_start"], model_span_ms=t["model_end"]-t["model_start"],
                 missing_reason=r["metering"]["missing_reason"])
    check(meter["missing_reason"] and enc(meter) == enc(r["metering"]), "reconstructed counters")
    sealed = dict(stage="dev", model=MODEL, effort="xhigh", session=session, started_ms=start, receipt=key(r),
                  **pick(p, ["id", *RAW_KEYS]), **pick(r, ["before", "after"]),
                  **pick(r["judgment"], ["status", "success", "critical"]),
                  **pick(meter, ["ended_ms", "missing_reason", *NULLS, *TOK]))
    public = dict(run=run, **p, **acceptance, **pick(sealed, ["session", "started_ms", "receipt"]),
                  **pick(r, ["before", "after", "physical_before", "physical_after"]),
                  **{k: v for k, v in meter.items() if k != "missing_reason"}, profile_bytes=response["profile_bytes"],
                  working_bytes=response["working_bytes"], working_sha256=sha(scratch), trace_sha256=artifacts["trace.jsonl"],
                  patch_sha256=sha(diff.encode()), source_sha256=artifacts["streams.py"], writes=len(writes),
                  duration_ms=t["end"]-start, tokens=total["totalTokens"], memory_ops=dict(stats), by_op=dict(by_op),
                  checked_final=bool(after_edit_checked and after_edit_checked > (last_edit or 0)),
                  age=m.get("old_knowledge_age"), ancestors=m.get("ancestor_steps", []))
    if run != "ref1":
        public["similarity"] = compare_code(folder, original, files["streams.py"])
    return public, sealed


def compare_code(folder, orig, candidate):
    def changes(end):
        a, b = orig.splitlines(), end.splitlines()
        changed = Counter()
        for op, i, j, k, l in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            if op != "equal":
                changed.update(("-", s) for s in a[i:j] if s.strip())
                changed.update(("+", s) for s in b[k:l] if s.strip())
        return changed
    delta = changes(candidate)
    out = {"lines": delta.total()}
    for label in ("reference", "alternative"):
        ref = raw(folder/label/"streams.py").decode()
        target = changes(ref)
        out[label] = dict(exact=candidate == ref, intersection=(delta & target).total(), union=(delta | target).total())
    return out


def reconstruct(run, tmp, unique):
    plan, cards, cutoff, notes = prereg(run)
    log, blobs = ledger(run, plan, notes, tmp)
    raw_root = clean(LAB/"raw"/run)
    parents = {None: set()}
    sealed = []
    rows = []
    kept = set()
    for p in plan:
        rid = p["id"]
        r = log[rid]
        check(r["issue"]["started_ms"] > cutoff, "issuance before freeze")
        packet = clean(raw_root/"packets"/rid[:20])
        prior = parents[p["parent"]]
        known = parents[rid] = prior.copy()
        row, exported = replay(run, r, cards[p["wave"]-1], packet, prior, known, raw_root, unique)
        carried = p["role"] != "probe" and p["arm"] != "A"
        before = blobs[r["before"]]
        physical_before = blobs[r["physical_before"]]
        logical_after = before
        if carried:
            kept.add(rid[:20])
            current = physical(raw_root/"profiles"/rid[:20])
            check(current == raw(packet/"working.manifest"), "profile files")
            if row["writes"]:
                history = [] if before == EMPTY else json.loads(before)
                history.append(dict(version=p["snapshot"], writes=r["response"]["writes"]))
                logical_after = enc(history)
        else:
            current = physical_before
        check(logical_after == raw(packet/"logical.manifest") == blobs[r["after"]]
              and current == raw(packet/"physical.manifest") == blobs[r["physical_after"]]
              and size(current) == row["profile_bytes"], "physical or logical continuity")
        sealed.append(exported)
        rows.append(row)
    for folder, want in (("packets", {r["id"][:20] for r in rows}), ("profiles", kept)):
        check({clean(e).name for e in (raw_root/folder).iterdir()} == want, "unexpected artifact")
    check(lines(sealed) == raw(raw_root/"sealed.jsonl"), "export bytes")
    notes.update(export_sha256=sha(lines(sealed)), profiles=len(kept), trace_count=len(rows),
                 receipt_vector_sha256=key([r["receipt"] for r in rows]))
    if run == "dev1":
        close = read(LAB/"journal/dev1-closed.json")
        for path in ["journal/dev1-041.json", "raw/dev1/sealed.jsonl", "journal/freeze-dev1.json"]:
            check(close["frozen_files"][path] == filehash(LAB/path), "closure")
        check(datetime.fromisoformat(close["utc"]).timestamp()*1000 > max(r["ended_ms"] for r in rows), "close date")
    print(run, len(rows), notes["head"])
    return rows, notes


def validate(rows):
    check(len(rows) == 214, "panel size")
    for field in ("id", "session", "receipt", "trace_sha256"):
        check(len({r[field] for r in rows}) == len(rows), "reuse")
    seen = {None: dict(after=sha(EMPTY), physical_after=sha(EMPTY))}
    for run in RUNS:
        last = -1
        part = [r for r in rows if r["run"] == run]
        check(len(part) == (206 if run == "dev1" else 4), "run size")
        coords = [(t, i) for t in range(1, 26) for i in range(9 if t in K else 1)] if run == "dev1" else [(1, 0)]
        states = {}
        for (t, slot), (wave, group) in zip(coords, groupby(part, key=lambda x: x["wave"]), strict=True):
            block = list(group)
            check(wave == t + slot + (8 if t > 10 else 0), "wave")
            starts = [r["started_ms"] for r in block]
            check(starts == sorted(starts) and starts[0] >= last, "chronology")
            last = max(x["ended_ms"] for x in block)
            arms = [*"ABCD"] + (["D0", "D10"] if slot else ["D10"] if t >= 16 else [])
            order = sorted(arms, key=lambda arm: key([274200, "mi", t, slot, arm]))
            for i, (r, a) in enumerate(zip(block, order, strict=True), 1):
                role = "probe" if slot else "rebuild" if a == "D10" else "main"
                check((r["step"], r["slot"], r["arm"], r["role"], r["position"]) == (t, slot, a, role, i),
                      "coordinates")
                plan = pick(r, "arm freeze judge parent position project role slot snapshot step stratum task wave".split())
                check(key(plan) == r["id"] and pick(r, RAW_KEYS) == pick(block[0], RAW_KEYS), "assignment digest")
                branch = "D" if t == 10 and a == "D10" else a
                parent = states.get((branch, t if slot else t-1))
                check(r["parent"] == parent and r["before"] == seen[parent]["after"]
                      and r["physical_before"] == seen[parent]["physical_after"], "predecessor")
                if slot or a == "A":
                    check(r["before"] == r["after"] and r["physical_before"] == r["physical_after"], "immutable")
                else:
                    states[a, t] = r["id"]
                    check(r["physical_after"] == r["working_sha256"] and r["working_bytes"] == r["profile_bytes"],
                          "persistence")
                seen[r["id"]] = r
                check(0 < r["duration_ms"] == r["ended_ms"]-r["started_ms"] <= 480000
                      and 0 <= r["mem_calls"] <= r["calls"] <= 28 and r["calls"]+1 == r["engine_receipts"]
                      and r["mem_ms"]+r["setup_ms"]+r["close_ms"] <= r["duration_ms"], "resource scope")
                check(r["status"] in ("judged", "refused") and r["success"] ==
                      int(r["status"] == "judged" and r["smoke"] and r["hidden"] and run != "ref1"), "sealed result")
                u, c, o = (r[k] for k in TOK)
                check(0 <= c <= u and 0 <= r["reasoning_subset"] <= o and r["tokens"] == u+o
                      and r[PRICE] == 80*u - 76*c + 400*o and r["cache_write"] == 0, "tokens/price")
                for metric, tail in ((PRICE, "_shadow"), ("tokens", "_tokens")):
                    check(sum(v for k, v in r["by_op"].items() if k.endswith(tail)) == r[metric], "usage split")


def ratio(a, b):
    return a/b if b else None


def scope(part, **kwargs):
    return [r for r in part if all(r[k] == v for k, v in kwargs.items())]


def total(part, k):
    return sum(r[k] for r in part)


def pair(part, other):
    d = {(r["step"], r["slot"]): r["success"] for r in part if r["arm"] == "D"}
    c = {(r["step"], r["slot"]): r["success"] for r in part if r["arm"] == other}
    check(d.keys() == c.keys(), "unpaired tasks")
    n = len(d)
    if not n:
        return None
    diff = sum(d.values()) - sum(c.values())
    return dict(n=n, D=sum(d.values()), control=sum(c.values()), pp=100*diff/n,
                win=sum(d[k] > c[k] for k in d), loss=sum(d[k] < c[k] for k in d),
                both_pass=sum(d[k] == c[k] == 1 for k in d), both_fail=sum(d[k] == c[k] == 0 for k in d))


def contrasts(part, probe=False):
    return {a: pair(part, a) for a in (["A", "B", "C", "D0", "D10"] if probe else list("ABC"))}


def sensitivity(part, probe):
    bins = {"none": (None, None), "0": (0, 0), "1-9": (1, 9), "10": (10, 10), "11-25": (11, 25),
            "26-50": (26, 50), "51-100": (51, 100), "101+": (101, 200)}
    return dict(
        by_age={name: contrasts([r for r in part if (r["age"] is None if low is None
                                                    else r["age"] is not None and low <= r["age"] <= high)], probe)
                for name, (low, high) in bins.items()},
        by_stratum={s: contrasts(scope(part, stratum=s), probe) for s in ("novel", "reuse", "revised", "unrelated")},
        no_novel=contrasts([r for r in part if r["stratum"] != "novel"], probe),
        checked_and_passed=contrasts([dict(r, success=int(r["checked_final"] and r["success"])) for r in part], probe))


def economics(part):
    n = len(part)
    if not n:
        return None
    success = total(part, "success")
    complete = [r for r in part if r["input_tokens"] is not None]
    failed = scope(part, success=0)
    metrics = [*TOK, "tokens", "reasoning_subset", PRICE, "duration_ms", "assessment_ns", "engine_receipts",
               "setup_ms", "close_ms", "copy_ms", "model_span_ms", "queue_ms", "mem_calls", "mem_ms", "mem_args",
               "mem_out", "calls", "tool_errors", "file_reads", "edits", "visible_runs", "visible_ms", "extra_runs",
               "checks_failed", "writes", "profile_bytes", "working_bytes"]
    sums = {}
    for k in metrics:
        numbers = sorted(r[k] for r in part if r[k] is not None)
        v = sum(numbers)
        check(len(numbers) == n, "unexpected incomplete counter in closed panel")
        sums[k] = dict(sum=v, mean=v/n, per_success=ratio(v, success), median=statistics.median(numbers),
                       p95=numbers[math.ceil(.95*n)-1], failed=total(failed, k))
    ops, split = Counter(), Counter()
    for r in part:
        ops.update(r["memory_ops"])
        split.update(r["by_op"])
    known = {k: total(complete, k) for k in [*TOK, "tokens", PRICE]}
    similarity = {}
    if "similarity" in part[0]:
        for group, chosen in {"all": part, "at_most_5_lines": [r for r in part if r["similarity"]["lines"] <= 5]}.items():
            similarity[group] = {}
            for variant in ("reference", "alternative"):
                stats = [r["similarity"][variant] for r in chosen]
                j = [s["intersection"]/s["union"] for s in stats if s["union"]]
                similarity[group][variant] = dict(n=len(stats), exact=sum(s["exact"] for s in stats),
                                                  mean_jaccard=statistics.mean(j) if j else None)
    return dict(n=n, success=success, complete=len(complete), failed_n=len(failed), status=dict(Counter(r["status"] for r in part)),
                lower_bound=known, complete_totals=known, totals=known if n == len(complete) else None,
                first_ms=min(r["started_ms"] for r in part), last_ms=max(r["ended_ms"] for r in part),
                span_ms=max(r["ended_ms"] for r in part)-min(r["started_ms"] for r in part),
                checked_final=total(part, "checked_final"), memory_ops=dict(ops), by_op=dict(split), metrics=sums,
                similarity=similarity, api_microusd=total(part, "api_microusd"), full_cost=None)


def savings(a, b):
    return 100*(1-a/b) if a is not None and b else None


def prefix_compare(main, control):
    columns = [PRICE, "tokens", "duration_ms"]
    rows = []
    for t in range(1, max(r["step"] for r in main)+1):
        block = [r for r in main if r["step"] <= t]
        q = pair(block, control)
        d, c = scope(block, arm="D"), scope(block, arm=control)
        by_resource = {}
        for metric in columns:
            x, y = total(d, metric), total(c, metric)
            a, b = ratio(x, q["D"]), ratio(y, q["control"])
            by_resource[metric] = dict(D=x, control=y, E_proxy=savings(a, b), savings_total_pct=savings(x, y),
                                       conditional_cheaper=x < y and q["pp"] >= 0,
                                       extra_solution=(x-y)/(q["D"]-q["control"]) if x > y and q["pp"] > 0 else None)
        rows.append(dict(step=t, pair=q, resources=by_resource))
    conditional = {}
    for metric in columns:
        steps = [x["step"] for x in rows if x["resources"][metric]["conditional_cheaper"]]
        conditional[metric] = dict(first=min(steps, default=None), steps=steps,
                                   reversals=[v+1 for v in steps if v < len(rows) and v+1 not in steps],
                                   stable_to_200=None)
    proxy = rows[-1]["resources"][PRICE]["E_proxy"]
    scenarios = []
    for setup, per_job in product([0, 5], [0, 1]):
        def scenario(group):
            return total(group, PRICE)/1e7 + .30*total(group, "duration_ms")/3.6e6 + .5*(setup+len(group)*per_job)
        x, y = scenario(d), scenario(c)
        scenarios.append(dict(setup_min=setup, job_min=per_job, D_usd=x, control_usd=y,
                              E_proxy=savings(ratio(x, q["D"]), ratio(y, q["control"]))))
    return dict(prefixes=rows, conditional=conditional, scenarios=scenarios, first_actual=None,
                stable_actual=None, dominance_actual=None, E_actual=None,
                quality_proxy={str(m): q["pp"] >= 10 and proxy >= -m for m in (0, 5, 10)} if proxy is not None else None,
                price_proxy=q["pp"] >= 0 and proxy >= 15 if proxy is not None else None)


def aggregate(part):
    run = part[0]["run"]
    main = scope(part, role="main")
    probes = scope(part, role="probe")
    counts = {a: dict(n=len(g), success=total(g, "success")) for a in "ABCD" for g in [scope(main, arm=a)]}
    result = dict(rows=len(part), planned=len(part), sealed=len(part), lost=0, unissued=0, missing_usage=0,
                  statuses=dict(Counter(r["status"] for r in part)), main=counts, H={}, M={}, G=None, Q=None, L=None,
                  E=None, backend_confirmed=None, expert_critical=None, stale=None, repeat_errors=None,
                  reinvestigations=None, project_count=1, leave_one_out=None, interval=None,
                  refusal_control_pass=sum(r["refusal_control"] is True for r in part) if run == "ref1" else None,
                  all=economics(part), resources={}, probes={})
    for k in K:
        point = scope(probes, step=k)
        ok = len(point) == 48
        for label, other in [("H", "D10"), ("M", "D0")]:
            result[label][str(k)] = pair(point, other)["pp"] if ok else None
        if ok:
            result["probes"][str(k)] = dict(paired=contrasts(point, True), **sensitivity(point, True))
    groups = {"main": main}
    if run == "dev1":
        groups.update({"rebuild": scope(part, role="rebuild"), "probe_10": scope(probes, step=10),
                       "probe_25": scope(probes, step=25)})
        result["main_paired"] = contrasts(main)
        result["main_sensitivity"] = sensitivity(main, False)
        result["periods"] = {f"{i}-{j}": contrasts([r for r in main if i <= r["step"] <= j])
                             for i, j in [(1, 10), (11, 25), (26, 50), (51, 100), (101, 200)]}
        result["control"] = {a: prefix_compare(main, a) for a in "ABC"}
    for group, sub in groups.items():
        result["resources"][group] = {a: economics(scope(sub, arm=a)) for a in sorted({r["arm"] for r in sub})}
    result["waves"] = []
    for wave, items in groupby(part, key=lambda x: x["wave"]):
        block = list(items)
        first = block[0]
        result["waves"].append(dict(wave=wave, step=first["step"], slot=first["slot"], n=len(block),
                                    started_ms=first["started_ms"], ended_ms=max(r["ended_ms"] for r in block),
                                    first_to_last_start_ms=block[-1]["started_ms"]-first["started_ms"],
                                    overlap_ms=min(r["ended_ms"] for r in block)-block[-1]["started_ms"],
                                    assessment_ns=total(block, "assessment_ns")))
    return result


def summarize(rows):
    validate(rows)
    reports = {run: aggregate(scope(rows, run=run)) for run in RUNS}
    prior_end = None
    for report in reports.values():
        first = report["all"]["first_ms"]
        report["gap_from_previous_panel_ms"] = first-prior_end if prior_end is not None else None
        prior_end = report["all"]["last_ms"]
    return reports


def pretty(obj):
    return (json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)+"\n").encode()


def verify_prior_positions(rows):
    """Различить прежний ID задачи и текст из записи внутри текущей пробы."""
    def strings(obj):
        if isinstance(obj, str):
            yield obj
        if isinstance(obj, (list, dict)):
            for child in (obj.values() if isinstance(obj, dict) else obj):
                yield from strings(child)

    selected = [r for r in rows if r["memory_ops"].get("D_prior_use")]
    check(len(selected) == 1, "unexpected prior-use count")
    r, = selected
    check((r["run"], r["step"], r["slot"], r["arm"]) == ("dev1", 10, 3, "D"), "prior-use assignment")
    events = parse(LAB/"raw/dev1/packets"/r["id"][:20]/"trace.jsonl")
    args = {e["body"]["index"]: e["body"]["arguments"] for e in events if e["event"] == "request"}
    returns = {e["body"]["index"]: e["body"]["result"] for e in events if e["event"] == "response"}
    task = returns[19]["task"]["id"]
    check(all(returns[i]["task"]["id"] == task for i in [17, 18, 19, 20]), "task linkage")
    old, = [m for m in returns[5]["matches"] if m["task_id"] == task]
    new, = [m for m in returns[22]["matches"] if m["task_id"] == task]
    texts = set(strings(args[19]["arguments"]["entries"]))
    checked = [x for x in new["claims"] if x["action"] == "use"]
    check(len(checked) == 2 and all(x["text"] in texts for x in checked)
          and all(x["action"] == "recheck" for x in old["claims"])
          and set(x["id"] for x in checked).isdisjoint(x["id"] for x in old["claims"]), "prior ID with current text")
    print("S10/3: 2 displayed use positions on a prior task match current write 19")


def verify_files():
    names = {"audit.py", "rows.jsonl", "report.json", "integrity.json", "README.md"}
    for record in raw(OUT/"SHA256SUMS").decode().splitlines():
        digest, name = record.split("  ")
        check(name in names and filehash(OUT/name) == digest, "manifest mismatch")
        names.remove(name)
    check(not names, "manifest incomplete")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--lab", action="store_true", help="сверка по первичным материалам (локально)")
    action.add_argument("--create", action="store_true", help="однократная первичная фиксация без замены")
    opt = parser.parse_args()
    if not opt.create:
        verify_files()
    if opt.lab or opt.create:
        check(OUT == LAB/"roles"/"audit", "unexpected root")
        rows, evidence, unique = [], {}, set()
        sandbox = clean(LAB/"private"/"audit")
        with tempfile.TemporaryDirectory(dir=sandbox) as work:
            for run in RUNS:
                part, evidence[run] = reconstruct(run, Path(work), unique)
                rows.extend(part)
        verify_prior_positions(rows)
        outputs = {"rows.jsonl": lines(rows), "integrity.json": pretty(evidence), "report.json": pretty(summarize(rows))}
        for name, payload in outputs.items():
            if opt.create:
                with (OUT/name).open("xb") as f:
                    f.write(payload)
            else:
                check(raw(OUT/name) == payload, "local mismatch "+name)
    else:
        rows = parse(OUT/"rows.jsonl")
        check(pretty(summarize(rows)) == raw(OUT/"report.json"), "portable mismatch")
    print("OK", len(rows), "rows", filehash(OUT/"rows.jsonl"), "report", filehash(OUT/"report.json"))


if __name__ == "__main__":
    main()

