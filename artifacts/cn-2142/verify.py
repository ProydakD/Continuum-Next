"""Офлайн-проверка локальной поставки 2.14.2; не импортирует проверяемый пакет."""
from __future__ import annotations

import argparse
import base64
import csv
from email.parser import Parser
from hashlib import sha256
import io
import json
from pathlib import Path, PurePosixPath
import re
from statistics import median
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
VERSION = "2.14.2"
BASE = "0d928b3301b32f06096fc85e01448cae7fc596c1"
WHEEL = f"continuum_next-{VERSION}-py3-none-any.whl"
DIST = f"continuum_next-{VERSION}.dist-info/"
OLD = "e95e65b2ab16ae11cf045a348344c0e23146532bdc861d24beac8f191b7f55bc"
RELEASE = "e2f8ab3530a03ad1d6b00b0828a2934644e5da1a9422092c8536d11fe0cfbbc1"
REPORTS = {"A1", "A2", "A3", "A4", "A5", "A6", "MCP", "GRAPH", "F1-F6"}
DEPENDENCIES = {
    'mcp==2.3.0; extra == "mcp"',
    'httpx<1,>=0.27; extra == "pilot"',
    'python-dotenv<2,>=1; extra == "pilot"',
    'numpy<3,>=1.26; extra == "semantic"',
    'onnxruntime<2,>=1.18; extra == "semantic"',
    'tokenizers<1,>=0.19; extra == "semantic"',
    'tree-sitter==0.25.2; extra == "ast"',
    'tree-sitter-javascript==0.25.0; extra == "ast"',
    'tree-sitter-typescript==0.23.2; extra == "ast"',
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(content):
    return sha256(content).hexdigest()


def safe(name):
    path = PurePosixPath(name)
    check(name and path.parts and not path.is_absolute() and ".." not in path.parts
          and str(path) == name and "\\" not in name and ":" not in name, f"Неверный путь: {name!r}")
    return name


def members(archive):
    names = {safe(name) for name in archive.namelist()}
    check(len(names) == len(archive.infolist()), "Повторяющийся путь в ZIP")
    return names


def sums(text, read):
    listed = set()
    for line in text.splitlines():
        value, sep, name = line.partition("  ")
        check(sep and re.fullmatch("[0-9a-f]{64}", value) and name not in listed, f"Строка манифеста: {line}")
        check(digest(read(safe(name))) == value, f"SHA-256: {name}")
        listed.add(name)
    return listed


def verify_sources(manifest, root=None):
    check(manifest["base"] == BASE, "Базовая ревизия")
    group = {}
    for name in ("original", "build", "tests", "all", "fixtures", "suite"):
        block = manifest[name]
        files = group[name] = block["files"]
        raw = "".join(f"{files[p]}  {safe(p)}\n" for p in sorted(files))
        check(digest(raw.encode()) == block["sha256"], f"Состав {name}")
    check(len(group["all"]) == 193 and len(group["fixtures"]) == 178
          and group["suite"] == group["all"] | group["fixtures"]
          and not group["all"].keys() & group["fixtures"].keys(), "Изоляция фикстур")
    check(len(group["build"]) == 62 and group["build"].items() <= group["all"].items()
          and group["tests"].items() <= group["all"].items(), "Набор входов")
    changed = {n for n, h in group["all"].items() if group["original"].get(n) != h}
    check(changed == set(manifest["changed"]) and group["all"].keys() - group["original"].keys()
          == set(manifest["added"]), "Список изменений")
    if root is not None:
        for name, value in group["suite"].items():
            check(digest((root / name).read_bytes()) == value, f"Изменился вход: {name}")
        for folder in ("continuum_next", "tests"):
            actual = {p.relative_to(root).as_posix() for p in (root / folder).rglob("*.py")}
            check(actual == {p for p in group["all"] if p.startswith(folder + "/")}, folder)
    print("build:", manifest["build"]["sha256"], "suite:", manifest["suite"]["sha256"])


def verify_wheel(path, manifest):
    check(path.name == WHEEL, "Имя wheel")
    files = manifest["build"]["files"]
    modules = {n for n in files if n.startswith("continuum_next/") and n.endswith(".py")}
    extra = {"licenses/LICENSE", "METADATA", "WHEEL", "entry_points.txt", "top_level.txt", "RECORD"}
    with ZipFile(path) as archive:
        names = members(archive)
        check(len(modules) == 59 and names == modules | {DIST + n for n in extra}, "Состав wheel")
        for name in modules:
            check(digest(archive.read(name)) == files[name], f"Модуль {name}")
        check(digest(archive.read(DIST + "licenses/LICENSE")) == files["LICENSE"], "Лицензия")

        def text(name):
            return archive.read(DIST + name).decode("utf-8").replace("\r\n", "\n")

        headers, _, readme = text("METADATA").partition("\n\n")
        meta = Parser().parsestr(headers)
        for key, value in {"Name": "continuum-next", "Version": VERSION, "Requires-Python": ">=3.11",
                           "Description-Content-Type": "text/markdown", "License-File": "LICENSE"}.items():
            check(meta.get_all(key) == [value], f"METADATA: {key}")
        check(sorted(meta.get_all("Provides-Extra", ())) == ["ast", "mcp", "pilot", "semantic"], "Extras")
        check(sorted(meta.get_all("Requires-Dist", ())) == sorted(DEPENDENCIES), "Зависимости")
        check(digest(readme.encode()) == files["README.md"], "Описание METADATA")
        wheel = Parser().parsestr(text("WHEEL"))
        check(wheel["Wheel-Version"] == "1.0" and wheel["Root-Is-Purelib"] == "true"
              and wheel.get_all("Tag") == ["py3-none-any"], "WHEEL")
        check(text("top_level.txt").strip() == "continuum_next", "Верхний уровень")
        check(text("entry_points.txt").strip() == "[console_scripts]\ncontinuum-next = continuum_next.cli:main",
              "CLI")
        rows = list(csv.reader(io.StringIO(text("RECORD"))))
        check(len(rows) == len(names) and {r[0] for r in rows} == names, "Состав RECORD")
        for name, hashed, size in rows:
            if name == DIST + "RECORD":
                check(not hashed and not size, "Строка RECORD")
                continue
            content = archive.read(name)
            signed = base64.urlsafe_b64encode(sha256(content).digest()).rstrip(b"=").decode()
            check(hashed == "sha256=" + signed and size == str(len(content)), f"RECORD: {name}")
    wheel_hash = digest(path.read_bytes())
    check(wheel_hash == RELEASE, "SHA-256 итоговой сборки")
    print(path.name, wheel_hash, path.stat().st_size, "bytes;", len(modules), "modules;", len(rows), "RECORD")
    return wheel_hash


def verify_contract(archive, folder, version):
    def read(key):
        return json.loads(archive.read(folder + key + ".json"))

    for i in range(1, 7):
        result = read(f"A{i}")
        check(result["fixed"] and not result["baseline"] and result["version"] == version, f"{folder}A{i}")
        check(read(f"legacy/F{i}")["pass"], f"{folder}F{i}")
    a1 = read("A1")["details"]
    check(a1["cases"] == len(a1["results"]) == 10 and not any(
        a1[key] for key in ("missed", "wrong_use", "index_scan_mismatch")), "A1")
    a2 = read("A2")["details"]
    groups = [a2["original"], a2["extra"]]
    profiles = [profile for group in groups for profile in group["profiles"].values()]
    cases = [row for profile in profiles for row in profile["cases"]]
    controls = [row for profile in profiles for row in profile["controls"]]
    check(all(r["ok"] for r in controls) and sum(len(r["results"]) for r in controls) == 38, "Контроли A2")
    check(all(group["audit_unchanged"] for group in groups) and len(cases) == 22 and all(
        r["conflict"] == ["needs_input"] * 2 and r["aligned_ok"] and r["direct_17kg"] for r in cases), "A2")
    a3 = read("A3")["details"]
    check(a3["auto_snapshot"] == a3["explicit_before"] != a3["explicit_after"] and a3["auto_snapshot"]
          and a3["auto_bytes"] <= a3["budget"] == 2048 and a3["blocked_after_withdraw"], "A3")
    check(read("A4")["details"]["mismatches"] == 0 and read("A5")["details"]["failed_reads"] == 0, "A4/A5")
    a6 = read("A6")["details"]
    check(all(a6[mode]["hint"]["exit"] == 0 for mode in ("plain", "watch"))
          and a6["watch"]["after_watch_change"]["exit"] == 3, "A6")
    graph = read("GRAPH")
    check((graph["nodes"], graph["edges"], graph["ancestor_count"]) == (21, 28, 19)
          and graph["all_checks_passed"] and graph["reads_unchanged"], "DAG")
    check([b["budget"] for b in graph["budgets"]] == [1024, 4096, 8192, 12288, 24576], "Бюджеты")
    for row in graph["budgets"]:
        check(all(row[k]["peak"] <= row["budget"] for k in ("full", "refs", "fetch"))
              and row["fetch"]["citations"] == 21, "Лимит Python")
    mcp = read("MCP")
    paths = mcp["graph"]["paths"]
    calls = mcp["invoice"]["reads"]
    check(mcp["transport"] == "stdio" and mcp["mcp"] == "2.3.0" and len(calls) == 6 and all(
        r["same_as_python"] and r["selected"] == "disputed" and not r["decisions"] for r in calls), "MCP")
    check(len(paths) == 6 and sorted(r["budget"] for r in paths) == [4096] * 3 + [24576] * 3 and all(
        r["complete_graph"] and (r["nodes"], r["edges"]) == (21, 28)
        and max(r["response_bytes"]) <= r["budget"] for r in paths), "Лимит MCP")


def verify_fixed(read):
    expected = {"selected": "disputed", "use": [], "warnings": ["contested"]}
    for name, total, key in (("standalone_counter", 32, "selected_by_method"),
                             ("method_assertions", 28, "by_method")):
        data = read(name)
        rows = data["results"]
        check(len(rows) == data["cases"] == total and data["unsafe_uses"] == 0
              and data["observed"] == {"input": 16, "first": 16, "second": 15}, name)
        for row in rows:
            check(row[key] == expected and row["by_id_and_path_contested"]
                  and row["index_scan_rebuild_equal"] and row["audit_unchanged"]
                  and row["retrieve_route"] == "next_step" and row["retrieve_status"] == "blocked"
                  and not row["unsafe_use"], name)
            if total == 32:
                ex = row["explanation"]
                check(row["context_action"] == "recheck" and row["context_first"] == "disputed"
                      and (ex["claim"], ex["evidence"], ex["reason"]) == ("count", "trace1", "contested"),
                      "Адрес опровержения")
    api = read("common_api")
    check(len(api["results"]) == 14 and api["audit_unchanged"] and api["full_scan_equal"]
          and all(r[k] == expected for r in api["results"] for k in ("method", "id", "path")), "API")
    for name, total in (("route_edges", 38), ("target_paths", 12)):
        data = read(name)
        check(data["audit_unchanged"] and len(data["rows"]) == total, name)
        for row in data["rows"]:
            auto, explicit = row["auto"], row["explicit"]
            if name == "route_edges":
                value = row["expected"]
                mode = row["explicit_mode"]
            else:
                value = {"eu/qa": "8 kg", "qa": "6 kg", "prod": "clarify"}[row["conditions"]]
                mode = row["mode"]
            if value == "clarify":
                check(auto["route"] == "clarify" and auto["status"] == "needs_input"
                      and auto["reason"] == "conflicting_fields" and not auto["has_result"]
                      and not auto["usable_text"] and auto["conflicts"] in
                      (["query", "version"], ["conditions", "query"]), "Конфликт меток")
                fields = ", ".join(auto["conflicts"])
                check(explicit == {"error": f"incompatible fields for {mode}: {fields}"}, "Явный отказ")
            else:
                check(all(x["status"] == "ok" and x["usable_text"] == [value]
                          and x["has_result"] for x in (auto, explicit)), "Полезный ответ")
                check(explicit["route"] == mode and auto["route"] ==
                      ("next_step" if row["query"] == "src/quotes.ts" else mode), "Адрес")
                if mode == "select":
                    check(auto["joint_usable"] and explicit["joint_usable"], "Совместная применимость")


def verify_probe(archive, folder, version, wheel_hash, *, full, release, mode="fixed", code=0):
    def read(key):
        return json.loads(archive.read(folder + key + ".json"))

    summary = read("summary")
    old = version == "2.14.1"
    check(summary["version"] == version and summary.get("wheel_sha256") == wheel_hash
          and summary["mode"] == mode and summary["full"] is full and summary["release"] is release
          and summary["exit_code"] == code and summary["expected_outcome"] == (code == 0)
          and not summary["errors"], folder)
    controls = {"independent_use"}
    if full:
        controls.update(("previous", "live_reads", "basis_and_cli", "ranking", "index_matches_scan"))
    check(summary["controls"] == dict.fromkeys(controls, True), f"{folder}контроли")
    check(len(summary["reports"]) == (12 if full else 6), f"{folder}отчёты")
    for key, entry in summary["reports"].items():
        place = "checks" if key == "positive" else "review/probes"
        check(entry["report_sha256"] == digest(archive.read(folder + key + ".json"))
              and entry["script_sha256"] == digest(archive.read(f"kit/{place}/{key}.py")), folder + key)
    status = "mismatch" if code else "reproduced" if old else "passed"
    for i, size in enumerate((32, 28, 6, 8)):
        group = summary["groups"][f"B{i+1}"]
        check(group["total"] == size and group["status"] == status and group["controls_ok"]
              and group["controls"] == (24,12,24,12)[i]
              and group["failed"] == ((8,16,6,8)[i] if old else 0)
              and group["baseline"] == old and group["fixed"] != old, f"{folder}B{i+1}")
        if i < 2:
            check(group["common_api_total"] == 14 and group["common_api_failed"] == (10 if old else 0), "API")
        if full:
            check(group["mcp_total"] == (12,12,7,1)[i]
                  and group["mcp_failed"] == ((4,4,3,1)[i] if old else 0), f"{folder}MCP")
    positives = read("positive")
    check(positives["passed"] and positives["audit_unchanged"] and len(positives["cases"]) == 9
          and all(x["passed"] for x in positives["cases"]), "Положительные контроли")
    if not old:
        verify_fixed(read)
    if not full:
        return
    methods = [x for case in read("method_stdio")["results"] for x in case["reads"]]
    routes = read("route_stdio")["rows"]
    check(summary["mcp"] == "2.3.0" and len(methods) == 12 and len(routes) == 8
          and all(r["same_as_python"] for r in methods + routes), "Паритет MCP")
    live = read("check_reads")
    check(live["audit_unchanged"] and not live["failures"] and live["a4"]["claims"] == 405
          and live["a4"]["cards"] == 135 and live["a4"]["quoted"] == 210 and live["a4"]["rejected"] == 465
          and live["a3"]["missing_snapshot"] == 0, "Контроль живого чтения")
    quote = read("quote_matrix")
    check(quote["audit_unchanged"] and quote["choices"] == 36 and quote["promised"] == 78
          and quote["failures"] == quote["inactive_text"] == 0 and len(quote["cli"]) == 4
          and all(x["exact"] and x["code"] == 0 for x in quote["cli"]), "Цитаты и CLI")
    previous = read("previous/summary")
    check(previous["version"] == version and previous["all_six"] and previous["expected_outcome"]
          and previous["exit_code"] == 0 and set(previous["results"]) == REPORTS
          and all(x["status"] == "passed" for x in previous["results"].values()), "Прежняя приёмка")
    verify_contract(archive, folder + "previous/", version)


def load(archive, name):
    return json.loads(archive.read(name))


def verify_tests(archive, manifest, wheel_hash):
    def csv_rows(name):
        return list(csv.DictReader(io.StringIO(archive.read(name).decode("utf-8-sig"))))

    summary = load(archive, "test-summary.json")
    prior = csv_rows("kit/review/suite/tests.csv")
    old = {r["test"] for r in prior}
    table = csv_rows("tests.csv")
    ids = {r["test"] for r in table}
    added = {r["test"] for r in table if r["added_in_2.14.2"] == "1"}
    check(len(old) == len(prior) == 1035 and len(table) == len(ids) == summary["distinct"] == 1067
          and ids == old | added and not old & added and sorted(added) == summary["new"]
          and not summary["missing"] and summary["wheel"] == wheel_hash
          and summary["suite"] == manifest["suite"]["sha256"], "Состав 1035 + 32")
    full = {"win-source", "linux-source", "win-installed", "linux-installed"}
    for label, run in summary["runs"].items():
        log = run["log"]
        text = archive.read(f"logs/{log}.stderr").decode().replace("\r\n", "\n")
        listed = re.findall(r"^test_\w+ \((test_[\w.]+)\)", text, re.M)
        values = {row["test"]: row[label] for row in table if row[label]}
        rc = 1 if label == "old-wheel" else 0
        check(len(listed) == len(values) == run["distinct"] and set(listed) == values.keys()
              and run["exit"] == rc == load(archive, f"logs/{log}.json")["exit"]
              and f"Ran {len(listed)} test" in text, log)
        skipped = {key: "skip: " + reason for key, reason in
                   re.findall(r"^test_\w+ \((test_[\w.]+)\) \.\.\. skipped (.+)$", text, re.M)}
        check(skipped == run["skipped"] == {k: v for k, v in values.items() if v.startswith("skip: ")}
              and len(skipped) == (2 if label in full else 0), "Пропуски: " + log)
        if label == "old-wheel":
            failed = re.findall(r"^FAIL: test_\w+ \((test_[\w.]+)\)", text, re.M)
            check(len(failed) == 159 and len(set(failed)) == 23 and set(failed) ==
                  {key for key, value in values.items() if value == "fail"} and not run["counts"].get("error"),
                  "Ожидаемые отказы на 2.14.1")
        else:
            check(re.search(r"\nOK(?: \(skipped=\d+\))?\s*$", text)
                  and all(v == "pass" or v.startswith("skip: ") for v in values.values()), log)
        if label in full:
            suffix = label.removeprefix("win-")
            discovered = load(archive, f"ids-{suffix}.json")
            check(discovered["suite_sha256"] == summary["suite"] and discovered["tests"] == sorted(ids)
                  and discovered["added"] == sorted(added) and values.keys() == ids, log)
        elif not label.startswith("interop-"):
            check(values.keys() == added, log)
    for row in table:
        for mode in ("source", "installed"):
            check(any(row[env + "-" + mode] == "pass" for env in ("win", "linux", "interop")), row["test"])
    check(set(summary["runs"]) == full | {"interop-source", "interop-installed", "python311", "python313",
                                          "old-wheel", "focused"}, "Набор платформ")
    print("unittest:", len(ids), "unique IDs;", len(old), "retained;", len(added), "added")


def verify_runs(archive, wheel_hash):
    index = load(archive, "commands.json")
    commands = {entry["label"]: entry for entry in index}
    check(len(index) == len(commands) and {f"logs/{label}.json" for label in commands} ==
          {p for p in archive.namelist() if p.startswith("logs/") and p.endswith(".json")}, "Журнал команд")
    for name in archive.namelist():
        if not name.startswith("logs/") or not name.endswith(".json"):
            continue
        row = load(archive, name)
        label = PurePosixPath(name).stem
        check(commands[label] == {"label": label, **row}, "Команда: " + label)
        for key in ("stdout", "stderr"):
            check(digest(archive.read(name[:-4] + key)) == row[key + "_sha256"], name)
    for label, status in (("kit", 0), ("version-negative", 2), ("negative", 1), ("before", 1),
                          ("baseline", 0), ("linux-baseline", 0), ("red", 1),
                          ("c1-independent-red2", 1), ("c1-frontier-red", 1), ("c2-path-punctuation-red", 1),
                          ("c2-replay-source", 0), ("c2-replay-installed", 0), ("c2-replay-build", 0),
                          ("c2-replay-wheel", 0), ("c2-replay-sha", 0), ("c2-linux-replay-full", 0),
                          ("c2-build", 0), ("c2-freeze", 0), ("c2-source-fast", 0), ("c2-source-full", 0),
                          ("c2-release", 0), ("c2-linux-release", 0), ("c2-wheel-transaction", 0),
                          ("c2-linux-delta", 0), ("c2-state2", 0), ("c2-linux-latency", 0), ("c2-latency", 0),
                          ("c2-verifier-controls", 0), ("c2-linux-offline-pins", 0)):
        check(load(archive, f"logs/{label}.json")["exit"] == status, label)
    linux = archive.read("logs/linux-freeze.stdout").decode().splitlines()
    pin, = (value for value in linux if value.startswith("pip @ file:"))
    check("/pip-24.2-py3-none-any.whl#sha256=" in pin, "Версия pip")
    linux[linux.index(pin)] = "pip==24.2"
    check(archive.read("requirements/linux-py312.txt").decode().splitlines() == linux
          and all(re.fullmatch(r"[\w.-]+==[\w.+-]+", line) for line in linux), "Переносимость зависимостей")
    verify_probe(archive, "checks/before/", "2.14.1", None, full=False, release=False, code=1)
    for runner in ("baseline", "linux-baseline"):
        verify_probe(archive, f"checks/{runner}/", "2.14.1", OLD, mode="baseline", full=True, release=False)
    verify_probe(archive, "checks/negative/", "2.14.1", OLD, full=True, release=False, code=1)
    for level in ("fast", "full"):
        verify_probe(archive, f"checks/c2-source-{level}/", VERSION, None, full=level == "full", release=False)
    for prefix in ("", "linux-"):
        folder = f"checks/c2-{prefix}release/"
        verify_probe(archive, folder, VERSION, wheel_hash, full=True, release=True)
        sql = load(archive, folder + "sql_cost.json")
        old = load(archive, f"checks/{prefix}baseline/sql_cost.json")
        check(sql == {**old, "package": VERSION} and len(sql["distinct"]) == 8 and len(sql["shared"]) == 6
              and all(len(x["measurements"]) == 3 and x["correct_and_equal"]
                      for x in sql["distinct"] + sql["shared"]), "Сверка SQL")
    verify_probe(archive, "checks/c2-linux-replay-full/", VERSION, wheel_hash, full=True, release=True)
    check(wheel_hash in archive.read("logs/c2-replay-sha.stdout").decode(), "Сборка из патча")
    other = "team/18/c2/reports/"
    verify_probe(archive, other, VERSION, wheel_hash, full=True, release=True)
    check(load(archive, other + "summary.json") == load(archive, "checks/c2-release/summary.json"),
          "Независимый повтор")
    for action in ("audit-inputs", "audit-ids-complete", "audit-results", "result"):
        check(load(archive, f"team/18/c2/{action}.json")["exit"] == 0, "Независимая сверка")
    print("B1..B4: 32/28/6/8; API: 14; controls: 9 + 24 + 12; MCP: 20; A1..A6 / F1..F6 / DAG: OK")


def verify_latency(archive, wheel_hash):
    samples = {(kind, n, sensitive) for kind in ("shared", "distinct")
               for n in (1, 10, 100, 1000) for sensitive in (True, False)}
    for label in ("latency", "linux-latency", "native-latency", "affinity-normal", "affinity-reverse",
                  "linux-affinity-normal", "linux-affinity-reverse"):
        pairs = load(archive, label + ".json")
        prefix = "linux-" if label.startswith(("linux-", "native-")) else ""
        log = "linux-native-latency" if label == "native-latency" else label
        check(load(archive, f"logs/c2-{log}.json")["exit"] == 0, log)
        pinned = "affinity" in label
        script = "scripts/pinned_latency.py" if pinned else "team/03/c1/pair_latency.py"
        if pinned:
            check(pairs["parent_writer"] == (VERSION if label.endswith("-reverse") else "2.14.1")
                  and pairs["pinned_cpu"] >= 0, label)
        check(pairs["sha256"] == wheel_hash and pairs["old_sha256"] == OLD and pairs["order"].startswith("AB/BA")
              and pairs["script_sha256"] == digest(archive.read(script))
              and pairs["sqlite"] == load(archive, f"checks/{prefix}baseline/summary.json")["sqlite"]
              and pairs["audit_unchanged"] and pairs["pairs"] == 20 and len(pairs["rows"]) == len(samples)
              and {(r["layout"], r["tasks"], r["case_sensitive"]) for r in pairs["rows"]} == samples, label)
        for row in pairs["rows"]:
            old, new = row["old_ns"], row["candidate_ns"]
            check(len(old) == len(new) == pairs["pairs"] and min(old + new) > 0
                  and row["identical_except_cursor_binding"] and row["own_cursor_unchanged"]
                  and "restart" in row["cross_version_error"]
                  and row["old_ms"] == median(old) / 1e6 and row["candidate_ms"] == median(new) / 1e6
                  and row["paired_delta_ms"] == median(b - a for a, b in zip(old, new)) / 1e6, label)
    print("latency: 7 x 16 x 20 paired reads, medians and cursor checks: OK")


def verify_independent(archive, wheel_hash):
    sql = load(archive, "team/03/c2/sql-comparison.json")
    check(sql["old_sha256"] == OLD and sql["candidate_sha256"] == wheel_hash
          and sql["official_matching_samples"] == 42 and sql["identical_extended_rows"] ==
          len(sql["identical_sql_vm_plan"]) == 16 and sql["probe_sha256"] == digest(archive.read("team/03/sql_names.py"))
          and sql["observations_sha256"] == [digest(archive.read(f"team/03/{phase}/result/observations.json"))
                                             for phase in ("base1", "c2")]
          and sql["official_sha256"] == [digest(archive.read(f"checks/{phase}/sql_cost.json"))
                                         for phase in ("baseline", "c2-release")], "SQL: независимая сверка")
    observations = []
    for phase, expected in (("base1", OLD), ("c2", wheel_hash)):
        raw = load(archive, f"team/03/{phase}/result/observations.json")
        check(raw["wheel_sha256"] == expected and raw["audit_unchanged"] and raw["imported_from_wheel"]
              and raw["probe_sha256"] == sql["probe_sha256"] and raw["sqlite"] == sql["sqlite"], phase)
        observations.append({(layout, r["tasks"], r["case_sensitive"]): r
                             for layout in ("distinct", "shared") for r in raw[layout]})
    keys = {(r["layout"], r["tasks"], r["case_sensitive"]) for r in sql["identical_sql_vm_plan"]}
    check(len(keys) == 16 and all(keys == m.keys() for m in observations), "Покрытие SQL")
    for row in sql["identical_sql_vm_plan"]:
        for run in observations:
            sample = run[row["layout"], row["tasks"], row["case_sensitive"]]
            check(sample["selected_task"] == "target" and sample["action"] == "use" and sample["correct_and_equal"]
                  and sample["measurements"] == [row["index"]] * 3 and sample["scan"] == row["scan"]
                  and sample["path_query_plan"] == row["plan"] and row["plan"][0].startswith("SEARCH search_terms "),
                  "План и результаты SQL")
        hits = 1 if row["layout"] == "distinct" else row["tasks"]
        steps = 372 + 33 * hits if row["case_sensitive"] else 412 + 38 * hits
        check(row["index"] == {"queries": 7 + hits, "steps": steps, "snapshots": hits, "event_reads": 0}
              and row["scan"]["event_reads"] == row["tasks"], "SQL: индекс и обход")
    check(sql["methods"]["before"]["wrong_use"] == ["B1", "B2"] and not sql["methods"]["after"]["wrong_use"]
          and all(v["attempts"] == 27 and v["index_scan_rebuild_equal"] for v in sql["methods"].values()),
          "Границы методов")
    verify_latency(archive, wheel_hash)
    clean = load(archive, "team/14/logs/c2/summary.json")
    m, c = clean["metadata"], clean["comparison"]
    check(load(archive, "team/14/logs/c2-runner.json")["code"] == 0 and m["release"] == VERSION
          and m["wheel_sha256"] == wheel_hash and m["wheel_rows"] == 65 and m["modules"] == 59
          and m["console"] == "continuum_next.cli:main" and clean["mcp"] == "2.3.0"
          and c["cli_equal"] == c["mcp_equal"] == 17 and c["expected_errors"] == 2
          and c["after"]["events"] == 33, "Чистая установка")
    transfer = load(archive, "team/15/evidence/c2/summary.json")
    commands = load(archive, "team/15/evidence/c2/commands.json")
    check(transfer["candidate_sha256"] == wheel_hash and transfer["baseline_sha256"] == OLD
          and transfer["passed"] and transfer["environment_restored"] and transfer["original_and_backup_verified"]
          and not transfer["rehearsal"] and len(commands) == 18 and all(x["exit"] == 0 for x in commands),
          "Перенос и возврат")
    stages = transfer["stages"]
    for phase, version, action, events in (("baseline", "2.14.1", "use", 21),
                                           ("upgrade", VERSION, "recheck", 22),
                                           ("rollback", "2.14.1", "use", 22)):
        row = stages[phase]
        check(row["version"] == version and row["events"] == events and row["index_ready"]
              and row["first"] == action and len(set(row["order"])) == 7, phase)
        if phase != "baseline":
            check(all("restart" in row["incoming"][k]["detail"] for k in ("retrieve","context","delta")), phase)
    warning, = stages["upgrade"]["warnings"]
    check(warning["basis"]["id"] == "trace1" and warning["claim"] == "count"
          and "contested" in warning["reasons"], "Опровержение после обновления")
    for run, count in (("probe", 18), ("boundary", 12)):
        folder = f"team/16/c2{run}-{wheel_hash[:8]}/"
        r = load(archive, folder + "summary.json")
        check(r["wheel_sha256"] == wheel_hash and r["cases"] == r["passed"] == len(r["results"]) == count
              and load(archive, folder + "python.json")["exit_code"] == 0
              and all(x["passed"] and all(x["checks"].values()) for x in r["results"]), folder)
    r = load(archive, "team/17/c2-verify.json")
    check(r["wheel"] == wheel_hash and r["total_rows"] == 442
          and r["runs"]["routing"]["stats"]["restart"] == 28, "Проверка маршрутов")
    for run in ("paths", "roots", "frontier", "routing", "neutral"):
        folder = f"team/17/c2-{run}/"
        call = load(archive, folder + "run.json")
        check(call["exit_code"] == 0 and call["sha256"] == call["sha256_after"] == wheel_hash
              and call["script_sha256"] == digest(archive.read(folder + "probe.py")), folder)
    print("isolated install, 2.14.1 -> 2.14.2 -> 2.14.1, SQL and independent cases: OK")


def verify_delta(archive, wheel_hash):
    data = load(archive, "transaction/transaction.json")
    check(data["baseline"] == OLD and data["candidate"] == wheel_hash, "Участники отката")
    for key, name in (("patch", "wheel.patch"), ("rollback", "ROLLBACK.sh")):
        check(data[key] == digest((ROOT / name).read_bytes()), name)
    text = (ROOT / "VERIFICATION.txt").read_text(encoding="utf-8")
    initial = None
    for name, folder, version, sha, rc in (("txn-baseline", "baseline", "2.14.1", OLD, 1),
                                            ("c2-txn-modified", "modified", VERSION, wheel_hash, 0),
                                            ("c2-txn-rollback", "rollback", "2.14.1", OLD, 1)):
        meta = load(archive, f"logs/{name}.json")
        if initial is None:
            initial = meta["argv"]
        check(meta["exit"] == rc and meta["argv"] == initial and name in data["commands"], name)
        for key in ("stdout", "stderr"):
            raw = archive.read(f"logs/{name}.{key}").decode("utf-8").replace("\r\n", "\n")
            check(raw in text, f"VERIFICATION.txt: {name}")
        verify_probe(archive, f"transaction/{folder}/", version, sha, full=False, release=False, code=rc)
    check(archive.read("logs/txn-baseline.stdout") == archive.read("logs/c2-txn-rollback.stdout"),
          "Идентичность вывода после отката")
    print("BASELINE / MODIFIED / ROLLBACK: 1 / 0 / 1 (recorded)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="Дополнительно сверить исходники с манифестом 2.14.2")
    args = parser.parse_args()
    required = {"README.md", "ROLLBACK.sh", "VERIFICATION.txt", "agents.json", "manifest.json", "tests.csv",
                "verification.zip", "verify.py", "wheel.patch", f"wheel/{WHEEL}"}
    verified = sums((ROOT / "SHA256SUMS").read_text(encoding="utf-8"), lambda name: (ROOT / name).read_bytes())
    check(verified == required and {p.name for p in (ROOT / "wheel").iterdir()} == {WHEEL}, "Состав поставки")
    manifest = json.loads((ROOT / "manifest.json").read_bytes())
    verify_sources(manifest, args.source)
    wheel_hash = verify_wheel(ROOT / "wheel" / WHEEL, manifest)
    team = json.loads((ROOT / "agents.json").read_bytes())
    check(len({role["id"] for role in team["agents"]}) == len(team["agents"]) == 15
          and sorted(i for role in team["agents"] for i in role["roles"]) == list(range(1,19))
          and all(a["model"] == "gpt-6.3-astra" and a["reasoning_effort"] == "xhigh" for a in team["agents"]),
          "Назначения команды")
    with ZipFile(ROOT / "verification.zip") as archive:
        files = members(archive)
        check(files == {"MANIFEST.sha256"} | sums(archive.read("MANIFEST.sha256").decode(), archive.read),
              "Состав доказательств")
        for filename in ("manifest.json", "tests.csv", "agents.json"):
            check(archive.read(filename) == (ROOT / filename).read_bytes(), filename)
        for role in team["agents"]:
            check(all(p in files for p in role["evidence"]), "Нет доказательства: " + role["id"])
        kit = {line[66:]: line[:64] for line in archive.read("kit/SHA256SUMS").decode().splitlines()}
        check(digest(archive.read("kit/SHA256SUMS")) ==
              "4df61bf68b985aac758043185ba50fe9517c174e20485a32613d438c345a33ce", "Манифест задания")
        check(len(kit) == 194 and all(kit.get(p[4:]) == digest(archive.read(p)) for p in files
                                     if p.startswith("kit/") and p != "kit/SHA256SUMS"), "Фиксация входного комплекта")
        pair = load(archive, "pair.json")
        check(pair["epoch"] == manifest["source_date_epoch"] and pair["build"] == manifest["build"]["sha256"]
              and len(pair["outputs"]) == 2 and pair["outputs"][0] == pair["outputs"][1]
              and pair["outputs"][0]["sha256"] == wheel_hash and pair["outputs"][0]["name"] == WHEEL
              and pair["outputs"][0]["bytes"] == (ROOT / "wheel" / WHEEL).stat().st_size, "Повторяемость сборки")
        check(digest(archive.read("source.patch")) == manifest["patch_sha256"], "Патч исходников")
        verify_tests(archive, manifest, wheel_hash)
        verify_runs(archive, wheel_hash)
        verify_independent(archive, wheel_hash)
        verify_delta(archive, wheel_hash)
    print("OK: offline evidence and release integrity; no tests re-executed.")


if __name__ == "__main__":
    main()
