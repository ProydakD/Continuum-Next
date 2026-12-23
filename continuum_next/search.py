"""Локальный лексический поиск. Словарь влияет только на выдачу, не на состояние."""
from __future__ import annotations

import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from .ledger import require_text

_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_NAME = re.compile(r"(?<![\w-])[a-zA-Z][a-zA-Z0-9_-]*(?![\w-])")
# Начинать только с границы. Иначе поиск кода в одном длинном слове квадратичен.
_CODE = re.compile(r"(?<![^\W_])[^\W_]+(?:[.:_-]+[^\W_]+)+", re.UNICODE)
_STOP = frozenset("и на по для как что это при или где почему проверь the a for of is and or to in".split())
_RUSSIAN = re.compile("[а-яё]+")
# Не словарная лемматизация. Окончания снимаются с конца, начиная с длинных.
_ENDINGS = sorted("""
    иями иях иям ием ией ия ию ии ие ий
    ами ями ах ях ам ям ом ем ов ев ей ью ой ую юю ых их ыми ими ым им ого его ому ему ая яя ое ее ые ие ый
    иться аться яться ился алась ились ется ются ятся ить ать ять али яли или ала яла ила ела ил ит ят ют
    а я у ю о е ё и ы ь й
""".split(), key=len, reverse=True)

_CONCEPTS = (
    "вход авторизация аутентификация логин login signin authentication auth",
    "выход logout signout", "ошибка ошибки ошибок сбой отказ error failure fail fault",
    "пароль password", "права разрешение доступ permissions permission access",
    "регистрация signup registration", "пользователь user account аккаунт",
    "сессия session сеанс", "проверка тест испытание тестирование test tests check validation",
    "сборка build компиляция compilation", "развертывание деплой релиз deployment deploy release",
    "откат rollback revert", "очередь queue", "кэш кеш cache", "запрос request",
    "ответ response", "сеть network", "подключение соединение connection connect",
    "зависимость dependency dependencies", "версия редакция version revision ревизия",
    "контракт contract спецификация specification", "таблица table", "журнал логи log logs",
    "база бд database db", "память memory", "поиск search retrieval", "оплата платёж payment",
    "экспорт выгрузка export", "импорт загрузка import", "ограничение лимит limit restriction",
    "производительность быстродействие performance", "источник source",
)


@lru_cache(maxsize=4096)
def _root(word: str) -> str:
    if not _RUSSIAN.fullmatch(word):
        return "word:" + word
    stem = word.replace("ё", "е")
    for ending in _ENDINGS:
        if stem.endswith(ending) and len(stem) - len(ending) >= 3:
            stem = stem[:-len(ending)]
            break
    return "root:" + stem


_SPLIT_NAME = re.compile(r"[ _-]|(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def _name_parts(token: str) -> list[str]:
    parts = _SPLIT_NAME.split(token)
    if not 2 <= len(parts) <= 5 or any(len(p) < 2 or p.casefold() in _STOP for p in parts):
        return []
    return [p.casefold() for p in parts]


def _keys(*parts: str, query: bool = False) -> set[str]:
    raw = " ".join(parts)
    text = raw.casefold()
    words = set(_WORD.findall(text)) - _STOP
    codes = set(_CODE.findall(text))
    # client.refresh_token и refresh_token.json содержат целое имя;
    # внутри самого refresh_token_extra подстроки не выделяем.
    qualified = {part for code in codes if "." in code or ":" in code
                 for part in re.split(r"[.:]+", code) if _CODE.fullmatch(part)}
    camel = set()
    if not query:
        for name in _NAME.findall(raw):
            if (len(name) <= 128 and name.isalnum() and name != name.lower()
                    and (pieces := _name_parts(name))):
                camel.add("camel:" + "_".join(pieces))
    return ({"word:" + w for w in words} | {_root(w) for w in words}
            | {"code:" + code for code in codes | qualified} | camel)


def _identifiers(*parts: str) -> set[str]:
    return ({"id:" + s for s in parts if s}
            | {"fold:" + s.casefold() for s in parts if s != s.casefold()})


def attempt_keys(row: dict) -> set[str]:
    source = row.get("source", "")
    return _keys(row["id"], row["text"], row.get("result", ""), row.get("retry_when", ""), source) | (
        _identifiers(row["id"], source))


def document(packet: dict) -> tuple[set[str], set[str], dict[str, set[str]]]:
    """Один набор полей и для инвертированного индекса, и для повторного чтения."""
    task = packet["task"]
    title = _keys(task["title"], task["objective"])
    keys = title | _keys(task["result"], task["next_step"]) | _identifiers(task["id"])
    for meta in (task.get("rule", {}), task.get("origin", {})):
        values = [meta[k] for k in ("key", "source", "id", "wing", "room") if isinstance(meta.get(k), str)]
        keys.update(_keys(*values, meta.get("scope", ""), meta.get("reason", "")), _identifiers(*values))
    claims = defaultdict(set)
    for row in packet["claims"]:
        claims[row["id"]].update(_keys(row["id"], row["text"], row.get("scope", ""), row.get("test", "")),
                                 _identifiers(row["id"]))
    for row in packet["evidence"]:
        claims[row["claim"]].update(_keys(row["id"], row["source"], row["text"]),
                                    _identifiers(row["id"], row["source"]))
        # Массовый пересмотр описывает замену, а не содержимое каждой старой записи.
        check = row.get("verification")
        if check and not check.get("pending") and check["verdict"] != "changed":
            claims[row["claim"]].update(_keys(check.get("reason", ""), check.get("version", "")))
    for row in packet["attempts"] + packet["experiments"]:
        terms = attempt_keys(row)
        for key in row["hypotheses"]:
            claims[key].update(terms)
    for terms in claims.values():
        keys.update(terms)
    return keys, title, claims


def _concepts(semantic: bool | list[list[str]]):
    if semantic is False:
        return
    if semantic is not True:
        if not isinstance(semantic, list) or not 1 <= len(semantic) <= 64:
            raise ValueError("semantic must be a boolean or 1..64 groups of aliases")
        for group in semantic:
            if not isinstance(group, list) or not 2 <= len(group) <= 16:
                raise ValueError("each concept needs 2..16 aliases")
            names = [require_text(name, "alias", 64) for name in group]
            for name in names:
                if not (_WORD.fullmatch(name) or _CODE.fullmatch(name)):
                    raise ValueError("a concept alias must be a word or code")
            if len({s.casefold() for s in names}) != len(names):
                raise ValueError("duplicate concept alias")
            yield names
    for group in _CONCEPTS:
        yield group.split()


def _alias(word: str) -> str:
    word = word.strip().casefold()
    return "code:" + word if _CODE.fullmatch(word) else _root(word)


def _identifier_forms(query: str) -> dict[str, int]:
    """Расширяем лишь целое имя с явными границами частей."""
    if len(query) > 128 or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9]*(?:[ _-][a-zA-Z0-9]+)*", query):
        return {}
    words = _name_parts(query)
    if not words:
        return {}
    forms = {"code:" + sep.join(words): 3 for sep in ("_", "-")}
    if " " in query:
        # Точное имя вывода может быть сильнее упоминания в тексте.
        suffix = "".join(word.capitalize() for word in words[1:])
        for first in (words[0], words[0].capitalize()):
            forms["id:" + first + suffix] = 5
    if " " in query or "_" in query or "-" in query:
        forms["camel:" + "_".join(words)] = 5
    return forms


class Query:
    """Несколько форм одного слова и его синонимы дают максимум один голос."""

    def __init__(self, query: str | None, focus: dict | None, semantic: bool | list[list[str]], *,
                 encoder_dir: str | Path | None = None, full_scan: bool = False):
        text = query if query else (focus["title"] + " " + focus["objective"] if focus else "")
        self.terms: dict[str, tuple[str, int]] = {}
        for key in sorted(_keys(text, query=True)):
            if key.startswith("word:"):
                root = _root(key[5:])
                self.terms[key] = (root, 4)
                if root.startswith("root:"):
                    # Один корень может сам оканчиваться как склоняемое слово: режим ↔ режима.
                    self.terms.setdefault("word:" + root[5:], (root, 3))
                    self.terms.setdefault("root:" + key[5:], (root, 3))
            elif key.startswith("code:"):
                self.terms[key] = (key, 6)
            else:
                self.terms[key] = (key, 3)
        # Метки источников шире синтаксиса ID (например, of/in).
        if query and (self.terms or (_WORD.search(query) and not re.search(r"\s", query))):
            self.terms["fold:" + query.casefold()] = ("id", 1)
            self.terms["id:" + query.casefold()] = ("id", 1)
            self.terms["id:" + query] = ("id", 2)
        originals = set(self.terms)
        active_groups = []
        for group in _concepts(semantic):
            aliases = [_alias(x) for x in group]
            slots = {self.terms[alias][0] for alias in aliases if alias in originals}
            if not slots:
                continue
            key = min(slots)
            if len(slots) > 1:
                # Сохраняем вес точного написания, но голосуем один раз, включая все формы слова.
                for term, (slot, weight) in self.terms.items():
                    if slot in slots:
                        self.terms[term] = (key, weight)
            active_groups.append(aliases)
        # Не даём общему синониму случайно усиливать первый прочитанный
        # слот. Слоты явных слов уже объединены, новых цепочек не строим.
        expansions = defaultdict(set)
        for aliases in active_groups:
            slot = next(self.terms[a][0] for a in aliases if a in originals)
            for alias in aliases:
                if alias not in originals:
                    expansions[alias].add(slot)
        for alias, slots in expansions.items():
            if len(slots) == 1:
                self.terms[alias] = (next(iter(slots)), 2)
        self.explicit_names: set[str] = set()
        if query and semantic is not False:
            # Нормализуем только вариант имени, не исходный адрес источника или границы строк.
            if len(query) <= 128:
                self._expand_name(re.sub(r"[ \t\u00a0]+", " ", query))
            for token in _NAME.findall(query):
                if token != query:
                    self._expand_name(token)
        if not focus and not self.terms:
            raise ValueError("context needs search terms or a task_id")
        self.vectors = None
        if encoder_dir is not None and semantic is not False:
            from .embeddings import Similarities

            self.vectors = Similarities(encoder_dir, text, full_scan)

    def _expand_name(self, token: str) -> None:
        forms = _identifier_forms(token)
        if not forms:
            return
        name = _alias(token)
        slot = self.terms[name][0] if name in self.terms else name
        if " " not in token:
            # Только целое составное имя, не его отдельные части или синонимы.
            self.explicit_names.add(name)
            self.explicit_names.update(forms)
        for term, weight in forms.items():
            previous = self.terms.get(term)
            if previous is None or (previous[0] == slot and previous[1] < weight):
                self.terms[term] = (slot, weight)

    def score(self, keys: set[str]) -> tuple[int, bool, int, int]:
        scores = {}
        for term in self.terms.keys() & keys:
            slot, weight = self.terms[term]
            scores[slot] = max(weight, scores.get(slot, 0))
        return scores.get("id", 0), not self.explicit_names.isdisjoint(keys), len(scores), sum(scores.values())

    def rank(self, relation: str, same_version: bool, hits: set[str], title: set[str],
             seq: int, similarity: float | None) -> tuple:
        priority = {"focus": 3, "linked": 2, "search": 1}[relation]
        lexical = self.score(hits)
        if self.vectors is not None:
            exact, explicit, coverage, strength = lexical
            relevance = 3 * coverage + strength + 12 * (similarity or 0)
            return priority, exact, same_version, explicit, relevance, self.score(title), seq
        return priority, same_version, lexical, self.score(title), seq
