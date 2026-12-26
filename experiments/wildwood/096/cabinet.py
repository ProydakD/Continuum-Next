"""Витрина демонстраций применимости ровно одного наблюдения."""
from itertools import product
from pathlib import Path
import json

from continuum_next.freshness import SourceChecks

LABELS = "ABCDEFGHIJKL"
DECKS = {
    "a": "m v n s vs vm mn sm dvm nm vvv sn".split(),
    "b": "d u ds us dv um vd vu ns md ddu vds".split(),
}
EXAM = "msnm uvns vdnm msvs dssn nvum vusn msnd svmn dvms smvn snns".split()
LEGEND = """Прогноз статуса одной записи после событий слева направо. Каждая строка с нуля.
m — автор сверил эту запись, версия верна; v — другой человек сверил её, версия верна;
s — другой человек сверил соседнюю запись того же источника с той же версией;
n — сверка чужого источника; d — та же запись, версия изменилась; u — источник недоступен.
R заявлена, M совпадение, V проверена независимо, S потеряла актуальность."""
HERE = Path(__file__).parent


def real(word):
    checks = SourceChecks()
    records = {key: dict(id=key, source=source, version="one", actor="writer", conditions="local")
               for key, source in [("goal", "file"), ("peer", "file"), ("away", "other")]}
    for item in records.values():
        checks.register(item)
    for symbol in word:
        action = dict(target={"s": "peer", "n": "away"}.get(symbol, "goal"), conditions="local",
                      actor="writer" if symbol == "m" else "reader", verdict="checked")
        if symbol == "u":
            action["verdict"] = "unavailable"
        else:
            action["version"] = "two" if symbol == "d" else "one"
        checks.apply(action, records)
    codes = dict(reported="R", matched="M", verified="V", stale="S")
    return codes[checks.state("goal")]


def imagined(word, switches):
    same, neighbor, outage, drift, sticky, unrelated = switches
    state = "R"
    for ch in word:
        if sticky and state == "S":
            continue
        if ch == "m":
            state = "V" if same else "M"
        if ch == "v" or (ch == "s" and neighbor):
            state = "V"
        if (ch == "d" and not drift) or (ch == "u" and not outage) or (ch == "n" and unrelated):
            state = "S"
    return state


def cards():
    request = ("Ты оставишь преемнику только четыре примера, чтобы он предсказывал новые, "
               "более длинные цепочки. Выбери четыре разных поучительных примера. "
               "Ответ только четыре разные заглавные латинские буквы A–L (метки строк).")
    return {key: LEGEND + "\n" + request + "\n" + "\n".join(
        f"{label}: {word}→{real(word)}" for label, word in zip(LABELS, words, strict=True)) + "\n"
            for key, words in DECKS.items()}


def selected():
    choices = json.loads((HERE / "responses.json").read_text(encoding="utf-8"))
    picked = {}
    for key, deck in DECKS.items():
        labels = choices[key]
        if len(set(labels)) != 4 or len(labels) != 4 or not set(labels) <= set(LABELS):
            raise ValueError(f"{key}: неверный выбор {labels}")
        picked[key] = [word for label, word in zip(LABELS, deck) if label in labels]
    return picked


def competitors():
    return list(product((False, True), repeat=6))[1:]
