"""Офлайн-проверка локального пилота, не процедура выдачи задания модели."""

import re
from collections import defaultdict
from datetime import datetime
from itertools import combinations

from .measure import command, measure
from .snapshots import digest, encoded, link, read, save, snapshot

PERMISSIONS = {"edit": "**/*.js", "read": "**/*", "search": "**/*",
               "test": "visible", "transfer": False}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def utc(value):
    instant = datetime.fromisoformat(value)
    require(instant.utcoffset() is not None and instant.utcoffset().total_seconds() == 0,
            "Нужна метка UTC")
    return instant


def verify_tree(path, package, sha):
    require(snapshot(path) == sha, "Изменён снимок")
    require(package["dependencies"] == {} and package["license"] in {"ISC", "MIT"},
            "Неподдерживаемая лицензия или зависимости")
    require(digest((path / "LICENSE").read_bytes()) == package["notice"], "Изменена лицензия")
    for f in path.rglob("*"):
        require(not f.is_file() or f.suffix == ".js" or f.name in {"package.json", "LICENSE"},
                "Неожиданный файл в выдаче")


def verify_receipt(source, obs, version, log):
    require(obs["revision"] == version["revision"] and obs["at"] == version["at"],
            "Различаются редакции")
    require(log["args"] == command(source, obs["probe"]) and log["tree"] == version["snapshot"],
            "Подменена команда или версия входа")
    require(digest(obs["probe"].encode()) == log["probe_sha256"], "Подменена проба")
    require(log["exit"] == 0 and log["stderr"] == "" and log["wall_ns"] > 0 and
            log["stdout"] == obs["stdout"] + "\n", "Не подтверждено измерение")
    require(utc(log["at"]) > utc(obs["at"]), "Неверная дата прогона")
    require(obs["text"].endswith(f'{obs["probe"]} → {obs["stdout"]}') and
            digest(obs["text"].encode()) == obs["sha256"], "Подменено наблюдение")


def validate_case(folder, row, selection):
    key = row["case"]
    require(re.fullmatch(r"iv-\d{2}", key), "Недопустимый ID")
    require(row["permissions"] == PERMISSIONS, "Изменены разрешения")
    info = read(folder / "inputs" / "records" / f"{key}.json")
    require(all(info[field] == row[field] for field in ("case", "project", "panel", "split")),
            "Потеряна привязка задачи")
    require(row["revision"] == info["base"] and row["snapshot"] == info["base_sha256"],
            "Подменена текущая версия")
    verify_tree(folder / "public" / key, info["base_package"], row["snapshot"])
    issue = selection["checks"][key]
    require(issue["body_version_match"] and not issue["edited_marker"] and
            issue["sole_parent_equals_merge_base"] and issue["first_post_at"] == info["requirement_at"],
            "Нет подтверждения версии требования или базы")
    history = info["history"]
    observations = row["observations"]
    require(len(history) == 2 and [o["session"] for o in observations] == [1, 2],
            "Ожидаются две сессии")
    cut = utc(info["requirement_at"])
    require(utc(history[0]["at"]) < utc(history[1]["at"]) < min(cut, utc(info["base_at"])),
            "В истории недопустима информация из будущего")
    require(len({info["base"], *(item["revision"] for item in history)}) == 3,
            "Не различаются ревизии")
    if row["panel"] == "primary":
        require(info["base_source_hash"] != history[0]["source_hash"], "Код не менялся")
    for obs, version in zip(observations, history, strict=True):
        session = str(obs["session"])
        source = folder / "inputs" / "historical" / key / session
        verify_tree(source, version["package"], version["snapshot"])
        log = read(folder / "inputs" / "logs" / key / (session + ".json"))
        verify_receipt(source, obs, version, log)
        yield source, obs, version


def shingles(folder, mask):
    grams = set()
    for path in folder.rglob("*.js"):
        tokens = re.findall(r"[\w$]+|[^\w\s]", path.read_text("utf8"))
        if mask:
            tokens = ["ID" if token[0].isalpha() else token for token in tokens]
        grams.update(tuple(tokens[i:i+7]) for i in range(len(tokens)-6))
    return grams


def overlap(folder, rows):
    trees = {}
    files = {}
    for row in rows:
        key = row["case"]
        path = folder / "public" / key
        trees[key] = [shingles(path, mask) for mask in (False, True)]
        files[key] = {digest(f.read_bytes()) for f in path.rglob("*.js")}
    result = []
    for left, right in combinations(rows, 2):
        a, b = left["case"], right["case"]
        ratios = [len(x & y) / max(1, len(x | y)) for x, y in zip(trees[a], trees[b], strict=True)]
        within = left["project"] == right["project"]
        count = len(files[a] & files[b])
        if not within:
            require(not count and max(ratios) < 0.5, "Пересечение семейств требует пересмотра")
        result.append({"left": a, "right": b, "same_family": within,
                       "shared_js": count, "jaccard7": ratios[0], "masked7": ratios[1]})
    return result


def verify_families(rows, selection):
    panels = defaultdict(list)
    families = {r["project"]: r for r in selection["projects"] if r["decision"] == "pilot"}
    require(len({r["owner"] for r in families.values()}) == len(families), "Общий владелец")
    for left, right in combinations(families.values(), 2):
        require(not set(left["roots"]) & set(right["roots"]), "Общий корень Git")
    for row in rows:
        project = row["project"]
        require(families[project]["split"] == row["split"] and row["split"] in {"dev", "check"},
                "Разделено семейство или запрошен final")
        panels[project].append(row["panel"])
    require(set(panels) == set(families) and
            all(sorted(pair) == ["guard", "primary"] for pair in panels.values()),
            "Обе панели обязательны")
    require(selection["unique_changes"] == len(rows) == len({row["case"] for row in rows}),
            "Повтор задачи или изменения")


def replay(folder, out, *, remeasure=False):
    for sub in ("inputs", "public"):
        path = folder / sub
        require(not link(path) and not any(link(f) for f in path.rglob("*")), "Обнаружена ссылка")
    index_file = folder / "public" / "index.json"
    index = read(index_file)
    selection = read(folder / "inputs" / "selection.json")
    require(index["schema"] == "IV/1" and index_file.read_bytes() == encoded(index) and
            digest(encoded(index)) == selection["index_sha256"], "Не сходится индекс")
    require(digest((folder / "criteria.md").read_bytes()) == selection["criteria_hash"],
            "Изменены критерии отбора")
    rows = index["cases"]
    verify_families(rows, selection)
    work = []
    for row in rows:
        for record in validate_case(folder, row, selection):
            work.append((row["case"], *record))
    comparisons = overlap(folder, rows)
    stabilities = {}
    for key, _, obs, _ in work:
        repeated = read(folder / "inputs" / "repeats" / key / f'{obs["session"]}.json')
        base = folder / "public" / key
        require(repeated["tree"] == snapshot(base) and
                repeated["args"] == command(base, obs["probe"]) and
                repeated["probe_sha256"] == digest(obs["probe"].encode()) and
                repeated["exit"] == 0 and not repeated["stderr"], "Не подтверждён повтор пробы")
        stabilities.setdefault(key, []).append(repeated["stdout"] == obs["stdout"] + "\n")
    for row in rows:
        expected = [row["panel"] == "guard", True]
        require(stabilities[row["case"]] == expected, "Не воспроизведено условие панели")
    checks = {"schema": index["schema"], "index_sha256": selection["index_sha256"],
              "cases": len(rows), "observations": len(work), "comparisons": comparisons,
              "unchanged_on_base": stabilities, "final": 0, "external_model_calls": 0}
    out.mkdir(parents=True, exist_ok=False)
    if remeasure:
        for key, source, obs, version in work:
            fresh = measure(source, obs["probe"])
            save(out / "logs" / key / f'{obs["session"]}.json', fresh)
            verify_receipt(source, obs, version, fresh)
            repeated = measure(folder / "public" / key, obs["probe"])
            name = f'{obs["session"]}.json'
            save(out / "repeats" / key / name, repeated)
            previous = read(folder / "inputs" / "repeats" / key / name)
            require(all(repeated[field] == previous[field] for field in
                        ("tree", "args", "probe_sha256", "exit", "stdout", "stderr")),
                    "Не совпали результаты пробы на базе")
    save(out / "verification.json", checks)
    return checks
