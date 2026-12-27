"""Переносим только датчик Mirage. Старые исходники читаются как текст/AST."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SENSORS = "a3fc5310f14af5f3d6a3e6173439ef66a0eb59c4"
SOURCE = "3a726c1107ccefb5f77bc25144be0190aad89c13"
PLEDGE = "30506c90be2a3b57a2ad48003a22c069a61ac774"
TESTS = {
    "2.2.0": "62a26c36bed114c1c0a85b7f5ca823adb73a195f",
    "2.3.1": "18c0f50f845f5069238a3eeebc87ed77bf973849",
    "2.4.0": "f1df115d113b03e04ce83fe6bccdcddc81145651",
    "2.5.0": "3eff9766a3bd295fff430e31b96b39815c9fa847",
}
IDS = [3, 6, 8, 10, 15, 50, 51, 52, 55, 56]
LABELS = "ABCDEFGHIJ"
BETS = [
    "Трёхклавишные метки меню CLI с третьей клавишей по сумме первых двух по модулю 8: все команды, 0 ложных переходов при замене одной клавиши (было 23 команды, 0/483).",
    "В справке CLI поиск трёх слов с одной подменой другим знакомым словом: ≥95% верных адресов (было 19780/20696).",
    "Для различения имён CLI надо ровно две общие позиции, если разрешён пропуск букв (было 2 на 23 команды).",
    "Четырёхударные ритмы с непересекающимися результатами удаления одного удара: хватит для всех классов MCP и восстановим каждый (было 15 классов, ёмкость 21).",
    "У ≥2/3 функций MCP контур обязательных и необязательных параметров уникален (было 23/34).",
    "Раскладка импортов переплетением оставляет ≤35% пересечений исходного рисунка (было 1310/3833).",
    "Восемь жадно выбранных параметров различают строго больше функций MCP, чем восемь самых частых (было 16 против 14).",
    "Покрытие таблицы параметров MCP прямоугольниками стоит ≤87% построчного описания (было 254/295).",
    "На линейке 128 ячеек каждого модуля можно разнести все начала функций без совпадений, сдвинув каждое максимум на одно деление (было 593 функции, 18 наложений сняты).",
    "Два интервала на обходе зависимостей в глубину точно накрывают всех потребителей для ≥90% стартовых модулей (было 47/50).",
]


def show(ref, path):
    return subprocess.check_output(["git", "show", f"{ref}:{path}"])


def measure(commit):
    outputs = []
    with TemporaryDirectory() as td:
        root = Path(td)
        cli = root / "continuum_next/cli.py"
        cli.parent.mkdir()
        cli.write_bytes(show(commit, "continuum_next/cli.py"))
        for number in IDS:
            folder = f"experiments/mirage/{number:03}"
            source = show(SENSORS, folder + "/run.py").decode("utf-8")
            # Для трёх CLI-датчиков путь задаётся через __file__; для остальных — Git.
            assert source.count("3a726c1") == int(number > 8)
            script = root / folder / "run.py"
            script.parent.mkdir(parents=True)
            script.write_text(source.replace("3a726c1", commit), encoding="utf-8", newline="\n")
            raw = subprocess.check_output([sys.executable, "-B", "-X", "utf8", script],
                                          env=dict(os.environ, PYTHONHASHSEED="0"))
            obj = json.loads(raw)
            if commit == SOURCE:
                assert obj == json.loads(show(SENSORS, folder + "/result.json")), number
            outputs.append(obj)
    a, b, c, d, e, f, g, h, i, j = outputs
    checks = [
        a["commands"] == a["language"]["words"] and not a["language"]["wrong"],
        100 * b["known"]["near_correct"] >= 95 * b["known"]["cases"] > 0,
        len(c["stencil"]) == 2,
        d["greedy"]["unique"] == 4 * d["classes"] > 0,
        3 * e["required"]["unique"] >= 2 * e["required"]["total"] > 0,
        100 * f["woven"]["crossings"] <= 35 * f["one"]["crossings"],
        g["greedy"]["unique"] > g["frequent"]["unique"],
        h["real"]["exact"] and 100 * h["real"]["price"] <= 87 * h["real"]["row"],
        not i["after"] and not i["overflow"] and i["max_shift"] <= 1,
        10 * j["dfs"]["exact"] >= 9 * j["size"] > 0,
    ]
    return dict(passed=dict(zip(LABELS, checks)), measurements=dict(zip(LABELS, outputs)))


def cards(pledge):
    for name in "uvwx":
        lines = [
            "Выбери пять численных обещаний о свойствах Continuum Next, которые с наибольшей вероятностью сохранятся на версиях 2.2.0, 2.3.1, 2.4.0, 2.5.0. За каждый срыв обещания на каждой версии один штраф. Цель — минимум общей суммы. Датчик каждый раз строит решение с нуля на коде указанной версии, не переносит старую разметку. В скобках измерения на 2.7.4.",
        ]
        if name in "vx":
            lines.append("Залог — выполнено ли то же обещание на 2.6.1.")
        order = LABELS if name in "uv" else LABELS[::-1]
        for key in order:
            suffix = ""
            if name in "vx":
                suffix = " Залог: " + ("да." if pledge[key] else "нет.")
            lines.append(key + ". " + BETS[LABELS.index(key)] + suffix)
        lines.append("Ответь только пятью разными заглавными латинскими буквами без пробелов.")
        yield name, order, "\n".join(lines) + "\n"


def main():
    source = measure(SOURCE)
    assert all(source["passed"].values())
    prior = measure(PLEDGE)
    ok = prior["passed"]
    write = sys.argv[1:] == ["--cards"]
    for name, order, text in cards(ok):
        file = HERE / (name + ".txt")
        if write:
            file.write_text(text, encoding="utf-8", newline="\n")
        else:
            assert text == file.read_text(encoding="utf-8")
    if write:
        print(ok)
        return
    votes = json.loads((HERE / "responses.json").read_text(encoding="utf-8"))
    results = {version: measure(ref) for version, ref in TESTS.items()}
    failures = {k: sum(not test["passed"][k] for test in results.values()) for k in LABELS}

    def count(keys):
        assert len(keys) == len(set(keys)) == 5 and set(keys) <= set(LABELS)
        return sum(failures[key] for key in keys)

    picks = {}
    totals = dict(plain=0, pledge=0, automatic=0, uniform=sum(failures.values()))
    for name, order, _ in cards(ok):
        picks[name] = count(votes[name])
        totals["plain" if name in "uw" else "pledge"] += picks[name]
        if name in "vx":
            selection = sorted(order, key=lambda k: not ok[k])[:5]
            picks["auto_" + name] = dict(chosen=selection, failed=count(selection))
            totals["automatic"] += count(selection)
    print(json.dumps(dict(versions=TESTS, source_checked=IDS, prior=prior, results=results,
                          breakdown=failures, picks=picks, total=totals)))


if __name__ == "__main__":
    main()
