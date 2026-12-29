"""Дополнительная статическая сверка доступности загрузчика. Исходы запуска не читает."""
from collections import Counter
import re
import sys
from pathlib import Path
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parent))
from field import HERE, OUT, check_inputs, encode, git, objects, read, rows, save, sha, strict


def direct_paths(views):
    # Второй путь, через разрешение rev:path самим Git, не через дерево из native.py.
    queries = []
    for rev, entry in views.items():
        required = entry["required"].replace(".", "/")
        for path, oid in entry["bootstrap"].items():
            queries.append((rev + ":" + path, oid))
        queries.append((rev + ":" + required + ".pyx", "blob"))
        for ext in (".py", ".pyc", ".pyd", ".so", "/__init__.py"):
            queries.append((rev + ":" + required + ext, "missing"))
    request = b"".join(k.encode() + b"\n" for k, _ in queries)
    out = git("cat-file", "--batch-check=%(objectname) %(objecttype)", request=request).decode()
    for (name, check), response in zip(queries, out.splitlines(), strict=True):
        ident, kind = response.split()
        if check == "missing":
            assert ident == name and kind == "missing"
        else:
            assert kind == "blob" and (check == "blob" or check == ident)
    return dict(revisions=len(views), direct_queries=len(queries),
                pyx_paths=len(views), unbuilt_alternatives_absent=5 * len(views))


def package_probe(selected):
    checks = {
        "pandas/_libs/__init__.py": {16: "import pandas._libs.pandas_parser"},
        "pandas/_libs/meson.build": {82: "'pandas_parser':", 84: "src/parser/pd_parser.c", 114: "py.extension_module("},
        "setup.py": {655: '"pandas._libs.pandas_parser"', 661: "pandas/_libs/src/parser/pd_parser.c"},
        "pyproject.toml": {},
    }
    urls = []
    for rank in [1, 6, 8]:
        for side in ("pre_rev", "next_rev"):
            rev = selected[rank - 1][side]
            urls.extend(rev + ":" + path for path in checks)
            tree = git("ls-tree", "-r", "--name-only", rev, "pandas/_libs").decode().splitlines()
            assert "pandas/_libs/src/parser/pd_parser.c" in tree
            assert not any(name.startswith(("pandas/_libs/pandas_parser.", "pandas/_libs/pandas_parser/")) for name in tree)
    stamps = {}
    for key, body in objects(urls):
        name = key.split(":")[1]
        text = body.decode()
        for number, token in checks[name].items():
            assert token in text.splitlines()[number - 1]
        if name == "pyproject.toml":
            project = tomllib.loads(text)["project"]
            assert project["requires-python"] == ">=3.9"
            constraints = project["dependencies"]
            assert constraints[-4:] == ["numpy>=1.26.0,<2; python_version>='3.12'",
                                        "python-dateutil>=2.8.2", "pytz>=2020.1", "tzdata>=2022.7"]
        stamps.setdefault(name, set()).add(sha(body))
    return dict(snapshots=6, parser_source_present=6, parser_importable_file_absent=6,
                bootstrap_distinct={k: len(v) for k, v in stamps.items()},
                corroborating_lines={k: sorted(v) for k, v in checks.items() if v})


def main():
    check_inputs()
    details = list(rows(OUT / "native-evidence.jsonl"))
    notes = list(rows(HERE / "native-dispositions.jsonl"))
    events = list(rows(OUT / "event-check.jsonl"))
    cards = strict()
    revisions = {}
    for rank, (record, note, event, card) in enumerate(zip(details, notes, events, cards, strict=True), 1):
        assert record["newest_rank"] == note["rank"] == rank
        assert record["id"] == event["id"] == card["id"]
        for rev, state in (("pre_rev", "pre"), ("next_rev", "ref")):
            item = record["states"][state]
            assert revisions.setdefault(card[rev], item) == item
    by_marker = Counter(("marker" if "pandas_native_api" in m["markers"] else "no_marker")
                        + ("_direct" if n["direct_native"][0] else "_no_direct")
                        for m, n in zip(details, notes, strict=True))
    timing = dict(pr_before_first_visible_git=sum(e["pr_created"] < e["earliest_git"] for e in events),
                  gap_before_pr_lt_minute=sum(e["before_pr_seconds"] < 60 for e in events),
                  gap_before_pr_lt_hour=sum(e["before_pr_seconds"] < 3600 for e in events),
                  gap_before_pr_lt_day=sum(e["before_pr_seconds"] < 86400 for e in events))
    groups = []
    for record in details:
        side = record["states"]["pre"]
        if not groups or groups[-1]["module"] != side["required"]:
            groups.append(dict(newest_rank=record["newest_rank"], module=side["required"],
                               first_imports=side["imports"], first_setup=side["setup_line"]))
        groups[-1]["oldest_rank"] = record["newest_rank"]
    result = dict(import_witness=direct_paths(revisions), technical_inputs=package_probe(cards),
                  marker_vs_direct=by_marker, chronology=timing, witness_groups=groups,
                  latest_200_without_direct=sum(not n["direct_native"][0] for n in notes[:200]),
                  deviations=[dict(rank=n["rank"], reason=n["additional"]) for n in notes if n["additional"]])
    save(HERE / "crosscheck.json", result)
    print(encode(result).decode())


if __name__ == "__main__":
    main()
