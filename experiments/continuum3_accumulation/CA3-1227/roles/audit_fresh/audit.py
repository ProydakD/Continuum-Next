"""Независимая сверка закрытого fresh02. Без флагов читает только комплект роли."""
import ast
from collections import Counter
import contextlib
from datetime import datetime
import difflib
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys

HERE = Path(__file__).resolve().parent
ARMS = "A B C D D0 D10 U".split()
PAIRS = "D-U D-D10 U-D10 D-D0 U-D0 D10-D0 D-A D-B D-C B-A C-A D0-A".split()
FIELDS = """run id arm step slot role wave session receipt status success started_ms ended_ms
input_tokens cached_input output_tokens shadow_deci_microusd calls mem_calls mem_ms setup_ms
close_ms profile_bytes before after physical_before physical_after patch_sha256""".split()
CONFIG = dict(model="gpt-6.3-astra", reasoning_effort="xhigh", fork_turns="none")
SEED = 274200
DB_HASH = "e331d82eb21912e4909ea238c85c496ef472e86b11f82a21f7c6b98b01921164"
SEALED_HASH = "7f7693069f23526acc608d90573de9b15a16f184389a789173ad472bd92dbbae"
GATE_HASH = "b68472a1fef3b088fd36f38ad78cf3d52f640083c8e7f5729acae539dab4cb83"
TIP = "b3ece469514f8c6cb5a3b7f191d761d2624b8d7893beee2bd0b80e0006d6e09d"


def check(ok, label):
    if not ok:
        raise ValueError(label)


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def filehash(path):
    check(not path.is_symlink() and not path.is_junction() and path.is_file(), "тип файла")
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def canon(value):
    return json.dumps(value, allow_nan=False, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def digest(value):
    return sha(canon(value))


def read(path):
    return json.loads(path.read_bytes())


def lines(path):
    raw = path.read_bytes()
    items = [json.loads(b) for b in raw.splitlines()]
    check(raw == b"".join(canon(x) + b"\n" for x in items), "JSONL")
    return items


def ordered(slot):
    return sorted(ARMS, key=lambda a: digest([SEED, "fresh02", 200, slot, a]))


def price(i, c, o):
    return 80 * (i - c) + 4 * c + 400 * o


def summary(rows):
    # Это фиксированная полная восьмёрка: при усечении прерываемся, не заполняем пробелы.
    check([(r["slot"], r["arm"]) for r in rows] ==
          [(s, a) for s in range(1, 9) for a in ordered(s)], "матрица расписания")
    for field in ("id", "receipt", "session"):
        check(len({r[field] for r in rows}) == len(rows), "повтор " + field)
    cells = {arm: {} for arm in ARMS}
    profiles = {}
    last_start = 0
    for r in rows:
        check(set(r) == set(FIELDS) and r["run"] == "fresh02" and r["role"] == "probe"
              and r["step"] == 200 and r["wave"] == r["slot"], "схема")
        for key in ("id", "receipt", "before", "after", "physical_before", "physical_after", "patch_sha256", "session"):
            check(re.fullmatch("[0-9a-f]{%d}" % (20 if key == "session" else 64), r[key]), key)
        for key in FIELDS[10:23] + ["wave", "slot", "step"]:
            check(type(r[key]) is int and r[key] >= 0, "неполный счётчик " + key)
        check(r["status"] == "judged" and r["success"] in (0, 1), "статус")
        check(r["cached_input"] <= r["input_tokens"] and r["shadow_deci_microusd"] ==
              price(r["input_tokens"], r["cached_input"], r["output_tokens"]), "эквивалент")
        elapsed = r["ended_ms"] - r["started_ms"]
        check(last_start <= r["started_ms"] and 0 < elapsed <= 360000 and
              r["mem_ms"] + r["setup_ms"] + r["close_ms"] <= elapsed, "часы")
        last_start = r["started_ms"]
        check(r["mem_calls"] <= r["calls"] <= 32, "лимит")
        check(r["before"] == r["after"] and r["physical_before"] == r["physical_after"], "запись в пробе")
        profile = (r["before"], r["physical_before"], r["profile_bytes"])
        check(profiles.setdefault(r["arm"], profile) == profile, "смена профиля")
        cells[r["arm"]][r["slot"]] = r["success"]
    check(profiles["D"] == profiles["U"] and profiles["A"] == profiles["D0"] ==
          (sha(b"empty-v1"), sha(b"empty-v1"), 0) and len(set(profiles.values())) == 5, "контроли")
    for s in range(1, 9):
        block = [r for r in rows if r["slot"] == s]
        check(max(r["started_ms"] for r in block) < min(r["ended_ms"] for r in block), "нет общего окна")
        if s < 8:
            check(max(r["ended_ms"] for r in block) <= rows[7*s]["started_ms"], "барьер")
    probes = {a: dict(n=len(v), success=sum(v.values())) for a, v in cells.items()}
    pairs = {}
    for pair in PAIRS:
        a, b = [cells[k] for k in pair.split("-")]
        matched = a.keys() & b.keys()
        if matched:
            counts = Counter((a[k], b[k]) for k in matched)
            w, l = counts[1, 0], counts[0, 1]
            pairs[pair] = dict(n=len(matched), win=w, loss=l, both=counts[1, 1],
                               neither=counts[0, 0], delta_pp=100 * (w - l) / len(matched))
    return {"fresh02": dict(rows=len(rows), probes=probes, pairs=pairs)}


def manifest(root):
    check(root.is_dir() and not root.is_symlink() and not root.is_junction(), "каталог профиля")
    entries = []
    for path in root.rglob("*"):
        check(not path.is_symlink() and not path.is_junction(), "ссылка в профиле")
        name = path.relative_to(root).as_posix()
        if path.is_dir():
            entries.append([name, "dir"])
        else:
            check(path.stat().st_nlink == 1, "общий профиль")
            entries.append([name, path.stat().st_size, filehash(path)])
    return canon(sorted(entries)) if entries else b"empty-v1"


def size(blob):
    if blob == b"empty-v1":
        return 0
    return sum(x[1] for x in json.loads(blob) if len(x) == 3)


def parents(lab, cards, gate, design):
    old = lab / "reg/hist02"
    locked = read(lab / "journal/freeze-hist02.json")
    closed = read(lab / "journal/hist02-closed.json")
    info = read(lab / "journal/fresh-parents.json")
    att = lab / "export/hist02/attestation.json"
    cert = read(att)
    check(design["origin"] == filehash(lab / "journal/freeze-hist02.json") ==
          closed["frozen_files"]["journal/freeze-hist02.json"] == cert["freeze"], "регистрация предка")
    check(cert["complete"] is True and cert["pending"] == 0 and cert["sealed"] == cert["planned"] == 1080
          and cert["run"] == locked["run"] == "hist02" and cert["events"] == info["origin"]
          and cert["events"]["events"] == 5400 and info["attestation"] == filehash(att)
          and cert["sealed_sha256"] == closed["frozen_files"]["raw/hist02/sealed.jsonl"]
          and closed["utc"] < gate["utc"], "свидетельство предка")
    engine = {p.relative_to(old).as_posix(): filehash(p) for p in (old / "engine").iterdir()}
    check(engine == {k: v for k, v in locked["files"].items() if k.startswith("engine/")}
          and filehash(old / "plan.jsonl") == locked["files"]["plan.jsonl"], "исходный план")
    hp = lines(old / "plan.jsonl")
    prior = {r["id"]: r for r in hp}
    check(len(prior) == len(hp) == 1080 and all(r["id"] == digest({k: v for k, v in r.items() if k != "id"})
                                                for r in hp), "исходные ID")
    sources = {}
    for a in ARMS[:-1]:
        probes = [r for r in hp if (r["arm"], r["step"], r["role"]) == (a, 200, "probe")]
        check([r["slot"] for r in probes] == list(range(1, 9)) and
              all(r["parent"] == probes[0]["parent"] and r["snapshot"] == cards[0]["snapshot"]
                  for r in probes), "исходные S200")
        sources[a] = probes[0]["parent"]
    sources["U"] = sources["D"]
    wanted = set(sources.values()) - {None}
    check(sources == design["sources"] and sources["A"] is sources["D0"] is None
          and len(wanted) == 4 and wanted == info["artifacts"].keys(), "родители")
    file = att.with_name("primary.jsonl")
    check(filehash(file) == cert["prefix_sha256"] == info["responses"], "хеш primary")
    # Не десериализуем посторонние строки, выводы прежних проб не извлекаем.
    labels = [b'"id":' + canon(k) for k in wanted]
    copies = {}
    with file.open("rb") as stream:
        for line in stream:
            if not any(k in line for k in labels):
                continue
            row = json.loads(line)
            key = row["id"]
            check(key in wanted and key not in copies, "строка родителя")
            plan = prior[key]
            arm = plan["arm"]
            check((row["run"], row["stage"], plan["step"], plan["slot"]) == ("hist02", "dev", 200, 0)
                  and sources[arm] == key, "режим родителя")
            refs = info["artifacts"][key]
            check(refs["state"] == "sealed" and row["logical_after"] == refs["after"] ==
                  row["artifacts"]["logical.manifest"] and row["physical_after"] ==
                  refs["physical_after"] == row["artifacts"]["physical.manifest"], "отпечатки")
            physical = manifest(lab / "raw/fresh02/profiles" / key[:20])
            check(size(physical) == row["profile_bytes"] and sha(physical) == refs["physical_after"], "копия")
            chain = []
            while key:
                step = prior[key]
                check(step["arm"] == arm and step["slot"] == 0 and step["step"] == 200 - len(chain), "цепь S")
                chain.append(step["snapshot"])
                key = step["parent"]
            check(len(chain) == (10 if arm == "D10" else 200), "глубина цепи")
            copies[row["id"]] = (refs["after"], physical, list(reversed(chain)))
    check(set(copies) == wanted and {p.name for p in (lab / "raw/fresh02/profiles").iterdir()} ==
          {k[:20] for k in wanted}, "комплект родительских профилей")
    copies[None] = (sha(b"empty-v1"), b"empty-v1", [])
    return sources, copies, set(prior)


def schedule(lab):
    root = lab / "reg/fresh02"
    freeze = read(lab / "journal/freeze-fresh02.json")
    gate = read(lab / "journal/fresh-admit.json")
    check(filehash(lab / "journal/fresh-admit.json") == GATE_HASH and
          freeze["run"] == "fresh02" and freeze["utc"] < gate["utc"], "допуск")
    check({f.relative_to(root).as_posix(): filehash(f) for f in root.rglob("*") if f.is_file()}
          == freeze["files"], "регистрация")
    for key in ("journal/freeze-fresh02.json", "journal/fresh-parents.json", "journal/hist02-closed.json",
                "reg/fresh-audit.md"):
        check(filehash(lab / key) == gate["frozen_files"][key], "привязка допуска")
    protocol = read(root / "protocol.json")
    design = read(root / "design.json")
    check(protocol["design"] == filehash(root / "design.json") and design["stage"] == "dev"
          and design["run"] == "fresh02" and design["projects"] == ["p02"] and design["arms"] == ARMS
          and design["mode"] == "historical" and design["seed"] == SEED and design["settings"] == CONFIG
          and design["cap"] == dict(actions=32, seconds=360, files=5, lines=220), "дизайн")
    for key in ("reg/fresh.md", "reg/rates.json", "reg/judging.md", "journal/freeze-hist02.json"):
        check(filehash(lab / key) == protocol["inputs"][key], "заморозка условий")
    rates = read(lab / "reg/rates.json")
    check(rates["policy"] == design["cost_basis"] and rates["api_dispatch_enabled"] is False
          and rates["limit_input_short"] == 272000 and rates["model"] == CONFIG["model"]
          and [rates["short"][k] for k in ("input", "cache_read", "output")] == [8, 0.4, 40], "тариф")
    artifact = lab / "export/fresh02/cards.jsonl"
    check(filehash(artifact) == protocol["card_sha256"] == freeze["cards"], "хеш карточек")
    cards = lines(artifact)
    local = lab / "private/locked-fresh02"
    for name in ("entries.jsonl", "metadata.jsonl"):
        check(filehash(local / name) == protocol["local"][name], "закрытая регистрация")
    meta = lines(local / "metadata.jsonl")
    entries = lines(local / "entries.jsonl")
    check([c["stratum"] for c in cards] == ["reuse"]*2 + ["revised"]*2 + ["unrelated"]*2 + ["novel"]*2
          and all(len({c[k] for c in cards}) == 8 for k in ("key", "task", "judge", "metadata", "entry")),
          "страты и уникальность")
    sources, copies, old_ids = parents(lab, cards, gate, design)
    plan = []
    for s, (card, m, e) in enumerate(zip(cards, meta, entries, strict=True), 1):
        links = card["ancestors"]
        check((card["run"], card["project"], card["step"], card["slot"]) == ("fresh02", "p02", 200, s)
              and card["admitted"] is True and card["snapshot"] == design["snapshot"]
              and bool(links) == (s < 7) and len(set(links)) == len(links)
              and all(0 < n < 190 for n in links) and card["age"] == min((200 - n for n in links), default=None)
              and all(card[k] == e[k] for k in ("ancestors", "slot", "step", "key", "stratum", "pre_rev"))
              and card["entry"] == digest(e) == m["entry_hash"] and card["metadata"] == m["card_hash"]
              and card["visible"] == digest(m["visible"]) == cards[0]["visible"]
              and len(m["visible"]) == card["file_count"]
              and all(m[k] == card[k] for k in ("task", "judge", "snapshot")), "карточка")
        for position, arm in enumerate(ordered(s), 1):
            item = {k: card[k] for k in ("step", "slot", "project", "stratum", "task", "judge", "snapshot")}
            item.update(arm=arm, role="probe", wave=s, position=position, parent=sources[arm], freeze=digest(protocol))
            plan.append(dict(item, id=digest(item)))
    check(plan == lines(root / "plan.jsonl") and freeze["plan"] == filehash(root / "plan.jsonl")
          and old_ids.isdisjoint(p["id"] for p in plan), "календарь выдач")
    return plan, meta, copies, int(datetime.fromisoformat(gate["utc"]).timestamp() * 1000)


def ledger(lab, plan):
    src = lab / "raw/fresh02/ledger.sqlite"
    check(filehash(src) == DB_HASH and not any(src.with_name(src.name + suffix).exists()
                                              for suffix in ("-wal", "-journal")), "исходная БД")
    copy = lab / "private/audit_fresh/ledger.sqlite"
    if not copy.exists():
        with src.open("rb") as f, copy.open("xb") as dest:
            shutil.copyfileobj(f, dest)
    check(copy.resolve() == copy and not copy.samefile(src) and filehash(copy) == DB_HASH, "копия БД")
    uri = copy.as_uri() + "?mode=ro&immutable=1"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        check(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "целостность SQLite")
        events = db.execute("SELECT seq,id,state,body,previous,sha FROM events ORDER BY seq").fetchall()
        blobs = dict(db.execute("SELECT sha,content FROM snapshots"))
        tip = db.execute("SELECT singleton,seed,seq,sha FROM tip").fetchall()
    seed = digest(["runner-v1", "dev", filehash(lab / "reg/fresh02/plan.jsonl")])
    check(len(events) == 280 and tip == [(1, seed, len(events), TIP)] and
          all(sha(v) == k for k, v in blobs.items()), "вершина и снимки")
    head = seed
    records = {p["id"]: dict(plan=p, stage="dev") for p in plan}
    schema = {"issued": {"issue", "before", "physical_before"},
              "response_saved": {"response", "after", "physical_after"},
              "judged": {"judgment"}, "sealed": {"metering"}}
    for i, (seq, key, state, body, previous, proof) in enumerate(events, 1):
        check(seq == i and previous == head and proof == digest([seq, key, state, body, previous]), "цепь событий")
        head = proof
        if i <= len(plan):
            check(state == "planned" and key == plan[i-1]["id"] and body.encode() == canon(plan[i-1]), "план БД")
        else:
            wave, j = divmod(i - len(plan) - 1, 28)
            ids = [p["id"] for p in plan[7*wave:7*wave+7]]
            kind = ("issued" if j < 7 else "response_saved" if j < 14 else "judged" if j % 2 == 0 else "sealed")
            check(state == kind and key in ids, "порядок фаз")
            if j < 7 or j >= 14:
                check(key == ids[j if j < 7 else (j-14)//2], "порядок волны")
            values = json.loads(body)
            check(body.encode() == canon(values) and values.keys() == schema[state]
                  and not records[key].keys() & values.keys(), "однократность событий")
            records[key].update(values)
        if i >= 56 and (i-56) % 28 == 0:
            anchor = lab / f"journal/fresh02-{(i-56)//28:03}.json"
            check(read(anchor) == dict(events=i, head=head), "якорь")
    check(set(blobs) == {r[k] for r in records.values() for k in ("before", "after", "physical_before", "physical_after")},
          "состав снимков")
    return records, blobs


def templates(lab):
    # Статически читаются лишь строковые части шаблонов; AST не исполняется.
    base = lab / "reg/hist02/engine"
    trees = {k: ast.parse((base / (k + ".py")).read_bytes()) for k in ("actions", "transport", "controls", "dmemory")}

    def literal(file, line):
        values = [n.value for n in ast.walk(trees[file]) if isinstance(n, ast.Constant)
                  and n.lineno == line and isinstance(n.value, str)]
        return max(values, key=len)

    hints = {"A": literal("actions", 62), "B": literal("controls", 42),
             "C": literal("controls", 58), "D": literal("dmemory", 40)}
    common = literal("actions", 40)
    first, rest = (base / "READER.txt").read_text("utf8").split("{{VISIBLE_TASK}}")
    middle, last = rest.split("{{TOOLS_AND_WORKSPACE}}")
    fmt, = [v for v in ast.walk(trees["actions"]) if isinstance(v, ast.JoinedStr) and v.lineno == 52]
    parts = [n.value for n in fmt.values if isinstance(n, ast.Constant)]
    headers = [sha(literal("transport", i).encode()) for i in (19, 20)]
    versions = read(lab / "reg/versions.json")
    check(filehash(lab / "reg/versions.json") == "dbee3e46ea123041789fc022ec5562e49efe53c6a5a6a7ae56ece1298261c1f8"
          and versions["client"] == "codex-cli 0.180.0" and versions["c"]["packages"]["mempalace"] == "3.12.0"
          and versions["d"]["packages"]["continuum-next"] == "2.7.4", "ведомость версий")

    def verify(plan, issue, request, thread):
        group = plan["arm"] if plan["arm"] in ("A", "B", "C") else "D"
        invitation = request["invitation"]
        check(invitation.startswith(first) and invitation.endswith(last), "шаблон")
        title, instructions = invitation[len(first):-len(last)].split(middle)
        check(sha(title.encode()) == plan["task"], "текст задания")
        visible_hint = "\n".join(instructions.splitlines()[1:5])
        check(digest(visible_hint.splitlines()) == "1f120b5c953983da6cd15f2d903aba2bd71ee3cb0296d02a8065e04fd9b9ed83",
              "согласованность видимой подсказки")
        fields = [issue["session"], plan["snapshot"], visible_hint, 5, 220, 32, 360]
        expected = "".join(a + str(b) for a, b in zip(parts[:-1], fields, strict=True)) + parts[-1]
        check(instructions == expected + hints[group] + ("" if group == "A" else "\n" + common), "инструкция")
        tools = request["tools"]
        catalogs = dict(A="f2e5e8700d45e39bd0afe6f6c6c53ecace3c6d053799aa227a30ca48d0108784",
                        B="4b754a9f60415bff2713ea8ecaa671ae023ae14d82c8bf1f60739d5cc60920af",
                        C="a8f9e19eb15ffd234b72c7397ef52c4c4f31ba1e0244aa24389fe27c99bdadc4",
                        D="2472963112839f677a53e01c889e056d338538da67b0da4aa0eaca91ed0d0686")
        names = sorted(t["name"] for t in tools)
        check(digest(tools) == catalogs[group] and request["config"] == CONFIG, "каталог операций")
        expected_thread = dict(model=CONFIG["model"], effort="xhigh", provider="openai", session=thread["session"],
                               isolated=True, ephemeral=True, inherited_files=0, initial_turns=0, parent=None,
                               instructionSources=[], turns=[], forkedFromId=None, parentThreadId=None,
                               attachedToThreadId=None, environments=[], cwd_match=True, cli="0.180.0",
                               requested=CONFIG, sandbox="read-only", tool_names=names,
                               base_sha256=headers[0], developer_sha256=headers[1])
        check(canon(thread) == canon(expected_thread), "свойства сессии")
    return verify


def check_diff(packet, visible):
    # Во всех наблюдаемых сдачах ровно один файл. Раскрываем только в памяти обратный diff.
    edits = read(packet / "changes.json")
    path, = edits
    check(path in visible, "область правки")
    patch = (packet / "patch.diff").read_bytes()
    diff = patch.decode().splitlines(keepends=True)
    check(diff[:2] == [f"--- a/{path}\n", f"+++ b/{path}\n"], "файл в патче")
    target = edits[path].splitlines(keepends=True)
    old, pos, count = [], 0, 0
    for line in diff[2:]:
        if line.startswith("@@"):
            hunk = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", line)
            offset = int(hunk[1]) - int(hunk[2] != "0")
            check(offset >= pos, "порядок блоков")
            old.extend(target[pos:offset])
            pos = offset
        else:
            check(line[0] in " +-", "формат патча")
            if line[0] != "-":
                check(target[pos] == line[1:], "расхождение с новой версией")
                pos += 1
            if line[0] != "+":
                old.append(line[1:])
            count += int(line[0] != " ")
    old.extend(target[pos:])
    check(0 < count <= 220 and sha("".join(old).encode()) == visible[path], "входной хеш правки")
    check("".join(difflib.unified_diff(old, target, "a/"+path, "b/"+path)).encode() == patch, "повторное построение diff")
    return path, "".join(old), edits[path], count


def counters(trace, response, packet, issue):
    t = response["timing"]
    final = response["final"]
    mark = [issue["started_ms"]] + [t[k] for k in
            "thread_start copy_start copy_end memory_start memory_ready model_start model_end memory_close memory_closed client_closed end".split()]
    check(mark == sorted(mark) and t["end"] - mark[0] <= 360000 and t["thread_start"] == trace[0]["ms"]
          and t["memory_ready"] <= trace[1]["ms"] <= t["model_start"] <= trace[2]["ms"]
          and trace[-1]["ms"] <= t["model_end"] and 0 < final["duration_ms"] <= t["model_end"] - t["model_start"],
          "привязка времени")
    check(final["status"] == "completed" and re.match(r"^[*#\s]*готово", final["final"], re.I)
          and len(final["final"].split()) <= 100, "тип завершения")
    path, original, target, touched = check_diff(packet, issue["visible"])
    active = original
    last_public = None
    stats = dict.fromkeys("calls mem_calls mem_args mem_out mem_ms file_reads edits visible_runs extra_runs tool_errors visible_ms checks_failed searches".split(), 0)
    writes, bills = [], []
    pending = None
    for event in trace[3:-1]:
        body, kind = event["body"], event["event"]
        if kind == "usage":
            bills.append(body)
            continue
        name = body["name"]
        if kind == "request":
            stats["calls"] += 1
            check(not pending and body["index"] == stats["calls"] <= 32
                  and name in response["thread_settings"]["tool_names"], "очерёдность вызовов")
            pending = event
            continue
        check(kind == "response" and pending and body["index"] == pending["body"]["index"]
              and name == pending["body"]["name"], "парность вызовов")
        dt = event["ms"] - pending["ms"]
        args, result = pending["body"]["arguments"], body["result"]
        pending = None
        check(body["budget"]["actions_left"] == 32 - stats["calls"] and
              abs((mark[0]+360000-event["ms"])//1000 - body["budget"]["seconds_left"]) <= 1, "остаток лимита")
        stats["tool_errors"] += int(isinstance(result, dict) and "error" in result)
        if name.startswith(("handoff_", "mempalace_", "continuum_")):
            stats["mem_calls"] += 1
            stats["mem_args"] += len(canon(args))
            stats["mem_out"] += len(canon(result))
            stats["mem_ms"] += dt
            if name in ("continuum_context", "continuum_recall"):
                check(args["version"] == issue["snapshot"], "версия поиска")
            if name == "continuum_project":
                check(result["watch"] is False and result["initialized"] is (response["profile_bytes"] > 0),
                      "наблюдение и инициализация профиля")
            if name in ("handoff_edit", "handoff_section", "handoff_write", "continuum_remember",
                        "mempalace_add_drawer", "mempalace_update_drawer") and isinstance(result, dict) and "error" not in result and result.get("success") is not False:
                writes.append(dict(operation=name, parameters=digest(args), confirmation=digest(result)))
        elif name == "edit_file":
            stats["edits"] += 1
            if "error" not in result:
                last_public = None
                for edit in args["edits"]:
                    check(edit["path"] == path and active.count(edit["old"]) == 1, "однозначность замены")
                    active = active.replace(edit["old"], edit["new"], 1)
                check(result["saved"] is True and result["sha256"] == {path: sha(active.encode())}, "снимок правки")
        elif name == "read_file":
            stats["file_reads"] += 1
            if "error" not in result:
                key = args["path"]
                expected = sha(active.encode()) if key == path else issue["visible"][key]
                check(result["sha256"] == expected, "прочитанная версия")
        elif name == "browse":
            stats["searches"] += 1
            check(all(item["path"] in issue["visible"] for item in result.get("hits", [])), "поиск")
        elif name == "run_checks" and "ok" in result:
            last_public = result["ok"]
            stats["visible_runs"] += 1
            stats["extra_runs"] += int(bool(args.get("extra")))
            stats["checks_failed"] += int(not result["ok"])
            stats["visible_ms"] += dt
    check(active == target and writes == response["writes"] and not pending
          and stats["calls"] == final["actions"] and last_public is True,
          "итог действий")
    channels = "inputTokens cachedInputTokens outputTokens cacheWriteInputTokens reasoningOutputTokens totalTokens".split()
    totals = dict.fromkeys(channels, 0)
    for bill in bills:
        inc = bill["last"]
        for k in channels:
            check(type(inc[k]) is int and inc[k] >= 0, "канал расхода")
            totals[k] += inc[k]
        check(inc["totalTokens"] == inc["inputTokens"] + inc["outputTokens"] and
              inc["cachedInputTokens"] <= inc["inputTokens"] <= 272000 and inc["cacheWriteInputTokens"] == 0
              and inc["reasoningOutputTokens"] <= inc["outputTokens"] and bill["total"] == totals, "накопление расхода")
    check(len(bills) == final["actions"] + 1 and totals == final["usage"], "окончательная квитанция")
    i, c, o, cw, reasoning, _ = totals.values()
    stats.update(engine_receipts=len(bills), input_tokens=i, cached_input=c, output_tokens=o, cache_write=cw,
                 reasoning_subset=reasoning, shadow_deci_microusd=price(i, c, o), api_microusd=0, ended_ms=t["end"],
                 queue_ms=t["thread_start"]-mark[0], copy_ms=t["copy_end"]-t["copy_start"],
                 setup_ms=t["memory_ready"]-t["memory_start"], close_ms=t["memory_closed"]-t["memory_close"],
                 model_span_ms=t["model_end"]-t["model_start"])
    return stats, touched


def primary(lab):
    plan, materials, sources, admitted = schedule(lab)
    records, blobs = ledger(lab, plan)
    raw = lab / "raw/fresh02"
    check({d.name for d in (raw / "packets").iterdir()} == {r["id"][:20] for r in plan}, "пакеты")
    check(filehash(raw / "sealed.jsonl") == SEALED_HASH, "исходная выгрузка")
    sealed = lines(raw / "sealed.jsonl")
    verify_template = templates(lab)
    seen, answer, counts, changes, evidence = set(), [], Counter(), [], set()
    skipped, temporary = {}, set()
    overlaps = []
    prev_approved = admitted
    for s in range(1, 9):
        group = [records[p["id"]] for p in plan if p["slot"] == s]
        clocks = [x["response"]["timing"] for x in group]
        overlap = min(t["model_end"] for t in clocks) - max(t["model_start"] for t in clocks)
        overlaps.append(overlap)
        check(overlap > 0 and prev_approved <= min(x["issue"]["started_ms"] for x in group)
              and max(t["end"] for t in clocks) <= min(x["judgment"]["assessed_ms"] for x in group), "границы оценки")
        prev_approved = max(x["judgment"]["assessed_ms"] + x["judgment"]["elapsed_ms"] for x in group)
    for result, p in zip(sealed, plan, strict=True):
        rid = p["id"]
        rec = records[rid]
        issue, rsp, verdict, meter = (rec[k] for k in ("issue", "response", "judgment", "metering"))
        packet = raw / "packets" / rid[:20]
        check(packet.resolve() == packet, "маршрут пакета")
        files = set("changes.json logical.manifest patch.diff physical.manifest request.json trace.jsonl working.manifest".split())
        check({x.name for x in packet.iterdir()} == files | {"response.json", "verdict.json"}
              and {k: filehash(packet / k) for k in files} == rsp["artifacts"], "отпечатки пакета")
        check(canon(read(packet / "response.json")) == canon(rsp) and issue["assignment"] == rid == rsp["assignment"]
              and issue["session"] == rsp["session"] and (issue["model"], issue["effort"], issue["fork_turns"]) ==
              (CONFIG["model"], "xhigh", "none") and issue["started_ms"] < (1798510018-21600)*1000, "привязка ответа")
        check(all(issue[k] == p[k] for k in ("task", "judge", "snapshot"))
              and issue["visible"] == materials[p["slot"]-1]["visible"], "привязка входа")
        lh, physical, history = sources[p["parent"]]
        logical = (packet / "logical.manifest").read_bytes()
        scratch = (packet / "working.manifest").read_bytes()
        check(rec["before"] == rec["after"] == lh == sha(logical) and
              rec["physical_before"] == rec["physical_after"] == rsp["physical_parent_confirmed"] == sha(physical)
              and (packet / "physical.manifest").read_bytes() == physical == blobs[sha(physical)] and
              logical == blobs[lh] and rsp["profile_bytes"] == size(physical)
              and rsp["working_bytes"] == size(scratch), "неизменность источника")
        if p["arm"] != "A":
            check(scratch != physical and sha(scratch) not in temporary, "одноразовый рабочий профиль")
            temporary.add(sha(scratch))
        if history:
            sequence = json.loads(logical)
            writes = [item["version"] for item in sequence]
            check(len(set(history)) == len(history) and all(item["writes"] for item in sequence),
                  "логическая история")
            positions = [history.index(v) for v in writes]
            check(positions == sorted(set(positions)), "последовательность записей")
            omitted = [201-len(history)+i for i in range(len(history)) if i not in positions]
            if omitted:
                skipped[p["arm"]] = omitted
        trace = lines(packet / "trace.jsonl")
        request = read(packet / "request.json")
        prev, ms = None, issue["started_ms"]
        for event in trace:
            check(event["previous"] == prev and ms <= event["ms"], "целостность трассы")
            prev, ms = digest(event), event["ms"]
        check([x["event"] for x in trace[:3]] == ["issued", "thread", "started"] and
              trace[0]["body"] == issue and trace[1]["body"] == rsp["thread_settings"]
              and trace[2]["body"]["prompt_hash"] == sha(request["invitation"].encode())
              and trace[-1]["event"] == "complete" and trace[-1]["body"] == rsp["final"], "границы трассы")
        for key in (trace[1]["body"]["session"], trace[2]["body"]["turn"], digest(rsp)):
            check(re.fullmatch("[a-f0-9]{64}", key) and key not in seen, "повторное использование")
            seen.add(key)
        verify_template(p, issue, request, rsp["thread_settings"])
        stats, touched = counters(trace, rsp, packet, issue)
        counts.update(stats)
        changes.append(touched)
        missing = dict.fromkeys("confirmed cost_microusd memory_microusd repeat_errors reinvestigations stale incomplete_usage_lower_bound".split())
        check(meter["missing_reason"] and canon(dict(stats, **missing, missing_reason=meter["missing_reason"])) ==
              canon(meter), "счётчики журнала")
        check(read(packet / "verdict.json") == dict(assignment=rid, first=digest(rsp), judge=p["judge"], verdict=verdict),
              "привязка вердикта")
        ev = verdict["evidence"]
        check(ev["stable"] is True and ev["attempts"] == 3 and ev["checks"] == 5
              and re.fullmatch("[0-9a-f]{64}", ev["receipt"]) and verdict["elapsed_ms"] > 0
              and verdict["status"] == "judged" and verdict["critical"] == 0
              and verdict["success"] == verdict["passed"] in (0, 1), "заключение приёмки")
        evidence.add(ev["receipt"])
        expected = dict(id=rid, stage="dev", task=p["task"], snapshot=p["snapshot"], judge=p["judge"],
                        model=issue["model"], effort=issue["effort"], session=issue["session"],
                        started_ms=issue["started_ms"], ended_ms=stats["ended_ms"], before=lh, after=lh,
                        receipt=digest(rec), status="judged", critical=0, success=verdict["passed"],
                        missing_reason=meter["missing_reason"])
        expected.update({k: missing[k] for k in missing if k != "incomplete_usage_lower_bound"})
        expected.update({k: stats[k] for k in ("input_tokens", "cached_input", "output_tokens")})
        check(canon(expected) == canon(result), "выгрузка и первичная квитанция")
        source = dict(p, **stats)
        source.update(expected, run="fresh02", profile_bytes=size(physical), patch_sha256=filehash(packet / "patch.diff"),
                      physical_before=sha(physical), physical_after=sha(physical))
        answer.append({k: source[k] for k in FIELDS})
    print("events=280 anchors=9 snapshots=%d evidence_patterns=%d" % (len(blobs), len(evidence)))
    print("steps_without_logical_writes", skipped, "scratch_profiles", len(temporary))
    print("min_overlap_ms=%d lines=%d..%d" % (min(overlaps), min(changes), max(changes)))
    print({k: counts[k] for k in ("engine_receipts", "visible_runs", "checks_failed", "extra_runs", "tool_errors",
                                 "edits", "reasoning_subset", "api_microusd", "visible_ms", "model_span_ms")})
    print("assessment_ms", sum(r["judgment"]["elapsed_ms"] for r in records.values()))
    return answer


def main():
    check(sys.argv[1:] in ([], ["--primary"]), "допустим только --primary")
    bundle = {"README.md", "audit.py", "rows.jsonl", "report.json"}
    inventory = {name: filehash(HERE / name) for name in bundle}
    check((HERE / "SHA256SUMS").read_bytes() ==
          "".join(f"{inventory[name]}  {name}\n" for name in sorted(bundle)).encode(), "SHA256SUMS")
    rows = lines(HERE / "rows.jsonl")
    report = summary(rows)
    check(canon(read(HERE / "report.json")) == canon(report), "сводка")
    if sys.argv[1:]:
        check(canon(primary(HERE.parents[1])) == canon(rows), "ведомость и первичка")
        print("OK primary", DB_HASH)
    print("OK fresh02", len(rows), "rows", len(report["fresh02"]["pairs"]), "pairs", inventory["rows.jsonl"])
    print({k: sum(r[k] for r in rows) for k in FIELDS[13:22]})


if __name__ == "__main__":
    main()
