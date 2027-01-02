"""Офлайн-проверка локальной поставки 2.14.1; не импортирует проверяемый пакет."""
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
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
VERSION = "2.14.1"
BASE = "64f9e8c5e96d44d00f6e188a53bc8134c792f67c"
WHEEL = f"continuum_next-{VERSION}-py3-none-any.whl"
DIST = f"continuum_next-{VERSION}.dist-info/"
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
    for section in ("build", "suite", "all"):
        block = manifest[section]
        files = block["files"]
        raw = "".join(f"{files[name]}  {safe(name)}\n" for name in sorted(files))
        check(digest(raw.encode()) == block["sha256"], f"Состав {section}")
        check(files.items() <= manifest["all"]["files"].items(), f"Входы {section}")
    if root is not None:
        for name, value in manifest["all"]["files"].items():
            check(digest((root / name).read_bytes()) == value, f"Исходники изменились: {name}")
        package = {p.relative_to(root).as_posix() for p in (root / "continuum_next").glob("*.py")}
        check(package == {n for n in manifest["build"]["files"] if n.endswith(".py")}, "Состав пакета")
    print("build:", manifest["build"]["sha256"])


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
    print(path.name, wheel_hash, path.stat().st_size, "bytes;", len(modules), "modules;", len(rows), "RECORD")
    return wheel_hash


def verify_contract(archive, folder):
    def read(key):
        return json.loads(archive.read(folder + key + ".json"))

    for i in range(1, 7):
        result = read(f"A{i}")
        check(result["fixed"] and not result["baseline"] and result["version"] == VERSION, f"{folder}A{i}")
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


def verify_runs(archive, tests, wheel_hash):
    def result(name):
        return json.loads(archive.read(name))

    original = list(csv.DictReader(io.StringIO(archive.read("kit/review/tests.csv").decode("utf-8-sig"))))
    check({r["id"] for r in original} == set(tests["tests"]) - set(tests["new_ids"]), "Сверка ID ревью")
    for group in ("windows-311-wheel", "windows-313-wheel", "linux-312-wheel"):
        actual = {name for name, row in tests["tests"].items() if row.get(group) == "passed"}
        check(actual == set(tests["new_ids"]), f"{group}: новые тесты")
    for group in ("windows-suite", "linux-suite", "linux-wheel-suite"):
        check(tests["summary"][group]["run"] == len(tests["tests"]), group)
    for group in ("windows-interop", "linux-interop", "linux-wheel-interop"):
        check(tests["summary"][group]["passed"] == 1, group)
    for group in ("linux-regressions-before", "windows-313-before-03"):
        check(result("checks/" + group + "/command.json")["exit"] == 1, group)
    for name in archive.namelist():
        if not (name.startswith("checks/") and name.endswith("/command.json")):
            continue
        invocation = result(name)
        if "exit" not in invocation:
            check(name.replace("command.json", "launcher-error.json") in archive.namelist(), name)
            continue
        for stream in ("stdout.log", "stderr.log"):
            buf = archive.read(name.replace("command.json", stream))
            check(len(buf) == invocation[stream]["bytes"] and digest(buf) == invocation[stream]["sha256"], name)
    required = ("build-pair", "patch-01", "git-source", "git-wheel", "prepare", "upgrade", "downgrade",
                "clean-base", "clean-mcp", "linux-clean-base", "linux-clean-mcp", "linux-stdio-01",
                "transaction-02", "windows-rollback-02", "backup-ps-01", "source-command", "linux-source-command",
                "wheel-command", "linux-wheel-command", "linux-cost-command", "kit-replay-command",
                "archive-311-extract", "archive-311-command", "recipe-ps-01", *tests["summary"])
    for group in required:
        check(result("checks/" + group + "/command.json")["exit"] == 0, group)
    check(wheel_hash.upper().encode() in archive.read("checks/recipe-ps-01/stdout.log"), "Пересборка PowerShell")
    start, up, back = (result(f"checks/{p}/stdout.log") for p in ("prepare", "upgrade", "downgrade"))
    check(start["before"] == up["before"] and up["after"] == back["before"] == back["after"], "Журнал")
    check(up["version"] == VERSION and start["version"] == back["version"] == "2.14.0", "Версии перехода")
    check(up["pristine_backup_unchanged"] and back["pristine_backup_unchanged"], "Резервная копия")
    for path in ("team/15/pair-final/", "checks/linux-cost/"):
        commands, report = result(path + "commands.json"), result(path + "summary.json")
        check(commands["sha256"][WHEEL] == wheel_hash and all(row["exit"] == 0 for row in commands["commands"]), path)
        check(report["2.14.0"]["sql"] == report[VERSION]["sql"] and len(report[VERSION]["sql"]) == 14, path)
        for version in ("2.14.0", VERSION):
            check(report[version]["control_equals_fixture_except_version"], path + version)
            raw = result(path + f"sql-{version}.json")
            for kind in ("distinct", "shared"):
                for case in raw[kind]:
                    suffix = "case" if case["case_sensitive"] else "fold"
                    key = f"{kind}:{case['tasks']}:{suffix}"
                    check(case["correct_and_equal"] and case["measurements"] == [report[version]["sql"][key]] * 3,
                          path + key)
        for index, version in enumerate(("2.14.0", VERSION, VERSION, "2.14.0"), 1):
            trials = result(path + f"latency-{index}-{version}.json")
            check(trials["all_equal_full_scan"] and trials["no_changes_during_timed_reads"]
                  and trials["version"] == version and trials["results"].keys() == report[version]["sql"].keys()
                  and all(len(row) == 101 for row in trials["results"].values()), path + version)
            check(len(trials["integrity"]) == 2 and all(row == {"integrity": ["ok"], "foreign_keys": []}
                  for row in trials["integrity"].values()), path + "integrity")
    for phase in ("baseline", "modified", "restored"):
        data = result("transaction/txn-02/" + phase + "/results/summary.json")
        if phase == "modified":
            check(data["wheel_sha256"] == wheel_hash and data["exit_code"] == 0, phase)
        else:
            check(data["wheel_sha256"] == "b611e50703be80aba48562af51eb653c22aad7f425f134f12ddd22577f0b3a20"
                  and data["exit_code"] == 1, phase)
    for old_group in ("before/run-01/", "team/01/negative-control/"):
        old = result(old_group + "summary.json")
        check(old["exit_code"] == 1 and len(old["results"]) == 6 and all(
            row["status"] == "mismatch" for row in old["results"].values()), old_group)
    baseline = result("team/01/baseline/summary.json")
    check(baseline["mode"] == "baseline" and baseline["version"] == "2.14.0"
          and baseline["exit_code"] == 0 and baseline["results"].keys() == REPORTS, "Исходная сборка")
    for key, row in baseline["results"].items():
        check(row["status"] == ("passed" if key in ("F1-F6", "GRAPH") else "reproduced"), key)
    independent = json.loads((ROOT / "agents.json").read_bytes())
    check(independent["wheel_sha256"] == wheel_hash and independent["base"] == BASE, "Передача wheel")
    check(len({row["id"] for row in independent["agents"]}) == independent["unique_subagents"] == 18, "Команда")
    for row in independent["agents"]:
        for evidence in row["evidence"]:
            check(evidence in archive.namelist(), evidence)
    goals = result("team/17/second/second.json")
    links = result("team/18/final/run-index.json")
    check(goals["wheel_sha256"] == links["sha256"] == links["sha256_before"] == links["sha256_after"]
          == wheel_hash, "SHA независимых проверок")
    check(len(goals["runs"]) == 8 and all(run["status"] == 0 for run in goals["runs"]), "Независимый повтор A1–A2")
    for group, number in (("14", 172), ("15", 14), ("16", 90), ("17", 303), ("18", 37)):
        checks = goals["verified"][group]
        check(checks["status"] == 0 and sum(checks["verified"].values()) == number, f"A1–A2: {group}")
    transport = goals["verified"]["18"]
    check(transport["audit_unchanged"] and transport["server_exit"] == [0, 0, 0], "Независимый MCP")
    check(links["status"] == "pass" and links["checks_passed"] == 439 and links["accepted_cli_invocations"] == 28,
          "Независимый повтор A3–A6")
    parity = json.loads(archive.read("checks/linux-stdio-01/stdout.log").splitlines()[-1])
    check(parity["parity"] and parity["audit_unchanged"] and parity["tool_calls"] == 204
          and parity["counts"]["expected_explicit_refusal"] == 44, "Паритет stdio")
    print("Тесты, команды, переход между версиями, измерения и откат: OK")


def verify_results(archive, wheel_hash):
    for group in ("source", "linux-source", "wheel", "linux-wheel", "kit-replay", "archive-311"):
        folder = "checks/" + group + "/"
        summary = json.loads(archive.read(folder + "summary.json"))
        check(summary["mode"] == "fixed" and summary["version"] == VERSION and summary["exit_code"] == 0
              and summary["release_check"] and summary["full"] and summary["all_six"], group)
        check(summary["platform"] == ("Linux" if group in ("linux-source", "linux-wheel", "kit-replay") else "Windows"), group)
        check(summary["wheel_sha256"] == (wheel_hash if group in ("wheel", "linux-wheel", "archive-311") else None), group)
        check(summary["results"].keys() == REPORTS, group)
        for code, report in summary["results"].items():
            check(report["status"] == "passed"
                  and digest(archive.read(folder + code + ".json")) == report["report_sha256"], group + ": " + code)
        verify_contract(archive, folder)
        print(group, "A1–A6 MCP GRAPH F1–F6: passed")
    tests = json.loads(archive.read("tests.json"))
    check(tests["prior"] == 995 and tests["new"] > 0 and len(tests["tests"]) == tests["prior"] + tests["new"],
          "Количество тестов")
    for name, outcomes in tests["tests"].items():
        check("passed" in outcomes.values(), f"Нет успешного прогона: {name}")
    verify_runs(archive, tests, wheel_hash)
    print(len(tests["tests"]), "unique tests including", tests["new"], "new")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="Дополнительно сверить файлы рабочего дерева с манифестом")
    args = parser.parse_args()
    listed = sums((ROOT / "SHA256SUMS").read_text(encoding="utf-8"), lambda name: (ROOT / name).read_bytes())
    check(listed == {"README.md", "wheel/" + WHEEL, "agents.json", "verify.py", "verification.zip",
                     "VERIFICATION.txt", "wheel.patch", "ROLLBACK.sh"}, "Перечень поставки")
    with ZipFile(ROOT / "verification.zip") as archive:
        files = members(archive)
        contents = sums(archive.read("MANIFEST.sha256").decode(), archive.read)
        check(files == contents | {"MANIFEST.sha256"}, "Состав verification.zip")
        manifest = json.loads(archive.read("manifest.json"))
        verify_sources(manifest, args.source)
        wheel_hash = verify_wheel(ROOT / "wheel" / WHEEL, manifest)
        verify_results(archive, wheel_hash)
    print("OK:", len(listed), "release files;", len(contents), "verification files")


if __name__ == "__main__":
    main()
