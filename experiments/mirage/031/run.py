"""Разметка цитат предоставлена редактором, не угадывается программой."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.search import _keys

# Слова автора, цитата, тема, есть ли собственное буквальное «согласен».
rows = [
    ("Не моя позиция.", "Согласен на экспорт", "экспорт", False),
    ("Это вопрос?", "Согласен на откат", "откат", False),
    ("Кэш обсуждали вчера.", "Согласен сбросить кэш", "кэш", False),
    ("Согласен.", "Запускать сборку", "сборка", True),
    ("Согласен на проверку.", "", "проверка", True),
    ("Возражаю.", "Согласен открыть очередь", "очередь", False),
    ("Согласен с оговоркой.", "Изменить таблицу", "таблица", True),
    ("Версия неверна.", "Согласен", "версия", False),
]


def matches(query, text):
    return bool(_keys(query, query=True) & _keys(text))


results = {}
for mode in ("full", "silence", "split"):
    false_hits = true_hits = topics = 0
    for author, quote, topic, own in rows:
        full = author + " " + quote
        hit = matches("согласен", full if mode == "full" else author)
        false_hits += hit and not own
        true_hits += hit and own
        topics += matches(topic, author if mode == "silence" else full)
    results[mode] = dict(false_hits=false_hits, true_hits=true_hits, topics=topics)
print(json.dumps(results))
