"""Локальный лексический поиск. Словарь влияет только на выдачу, не на состояние."""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple

from .ledger import canonical, require_text

_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_NONWORD = re.compile(r"[^\w\x00-\x7f]")
# Из Other_ID_Start и Other_ID_Continue берём также знаки вне \w и категорий меток.
_OTHER_ID = frozenset("\u00b7\u0387\u200c\u200d\u2118\u212e\u309b\u309c\u30fb\uff65")
_INNER_SEPARATOR = re.compile(r"(?<=[a-z0-9])[_-](?=[a-z0-9])")
_SCRIPT_EXTENSION = re.compile(r"\.(?:[cm]?[jt]s|[jt]sx)$", re.IGNORECASE)
_SYMBOL = ("different_symbol", "case_variant", "symbol_variant", "symbol")
_STOP = frozenset("и на по для как что это при или где почему проверь the a for of is and or to in".split())
# Не меняем словарь индекса и ранжирование обычного поиска.
_FUNCTION_WORDS = _STOP | frozenset("""
    в с во из не за к над перед через про между под без от ещё только а об до но если ли когда мы он она
    они зачем чем уже я который on by where into from over under at this that with as an when why does do
    was has but if it without our your are were
""".split())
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


class _SymbolPatterns(NamedTuple):
    code: re.Pattern
    component: re.Pattern
    name: re.Pattern


@lru_cache(maxsize=64)
def _patterns(extra: str) -> _SymbolPatterns:
    # Начинать только с границы. Иначе поиск кода в одном длинном слове квадратичен.
    char = rf"[\w{extra}$]"
    qualified = rf"#?{char}+(?:[.:-]+#?{char}+)+"
    code = rf"(?<![\w{extra}$#])(?:{qualified}|#{char}+|[^\W_]*[$_{extra}]{char}*|{char}+(?=\(\)))"
    component = rf"#?{char}+(?:-{char}+)*"
    name = rf"(?<![\w{extra}$#-])[a-zA-Z][a-zA-Z0-9_-]*(?![\w{extra}$#-])"
    return _SymbolPatterns(re.compile(code), re.compile(component), re.compile(name))


def _symbols(text: str) -> _SymbolPatterns:
    # ECMAScript IdentifierPart шире Python \w. Добавляем к классу только
    # встретившиеся знаки, сохраняя исходные кодовые точки без нормализации.
    if text.isascii():
        return _patterns("")
    extra = {ch for ch in _NONWORD.findall(text)
             if ch in _OTHER_ID or unicodedata.category(ch) in {"Mn", "Mc", "Pc", "Cn"}}
    return _patterns("".join(sorted(extra)))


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
_CHECK_VERBS = frozenset({"assert", "check", "compare", "expect", "verify"})
_EQUALITY_CHECK = re.compile(r"(?:not)?(?:deep)?(?:strict)?equal", re.IGNORECASE | re.ASCII)
_CHECK_LITERAL = re.compile(
    r"""(?<=[\w$)\]])\s*(?:\?\.\s*)?\[\s*(['"`])(?P<member>[\w$#]+)\1\s*\]"""
    r"""|'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|`(?:\\.|[^`\\])*`""", re.DOTALL)
_CALL = re.compile(r"\s*\(")
_SIZE_PROPERTIES = frozenset({"length", "byteLength", "size"})


def _name_parts(token: str) -> list[str]:
    parts = _SPLIT_NAME.split(token)
    if not 2 <= len(parts) <= 5 or any(len(p) < 2 or p.casefold() in _STOP for p in parts):
        return []
    return [p.casefold() for p in parts]


def _variant_key(code: str) -> str:
    # Только ключ кандидата. Границы слов в camelCase сверяем по исходному упоминанию.
    return "symbol:" + _INNER_SEPARATOR.sub("", code.casefold())


def _letters_and_digits(code: str) -> str:
    # Только для обнаружения соседнего имени, которое нельзя считать общим замером.
    return "".join(ch for ch in code.casefold() if ch.isalnum())


def _path_part(text: str, match: re.Match) -> bool:
    # Разделитель в аргументе, комментарии или регулярном выражении после
    # вызова не превращает сам вызов в путь.
    start, end = match.span()
    return bool(start and text[start - 1] in "/\\") or text.startswith(("/", "\\"), end)


def _literal_address(match: re.Match) -> str:
    # obj["method"]() — вызов, а имя в сообщении проверки не задаёт адреса.
    if member := match["member"]:
        return "." + member
    literal = match.group()
    return literal if literal.startswith("`") and "${" in literal else " "


def _value_check(text: str, *, counter: str | None = None) -> tuple[str, str] | None:
    """Отделяем только внешний вызов проверки. Вложенные вызовы сохраняют адрес."""
    callee, _, tail = text.partition("(")
    arguments, closed, _ = tail.partition(")")
    if not closed:
        return None
    if counter:
        callee = ".".join(part.strip() for part in callee.split("."))
    owner, _, method = callee.strip().rpartition(".")
    # У опровержения проверка может быть цепочкой или отдельной функцией сравнения.
    helper = owner.partition(".")[0] if counter else owner
    if not method.isidentifier() or (helper and not helper.isidentifier()):
        return None
    if helper not in _CHECK_VERBS:
        if owner and _SPLIT_NAME.split(owner, 1)[0] != "test":
            return None
        assertion = counter and not owner and (method == "ok" or _EQUALITY_CHECK.fullmatch(method))
        if _SPLIT_NAME.split(method, 1)[0] not in _CHECK_VERBS and not assertion:
            return None
    if not counter:
        # Подтверждение по-прежнему требует простого имени в одиночной проверке.
        if "(" in tail or not any(arg.strip().replace("$", "_").isidentifier() for arg in arguments.split(",")):
            return None
        return callee, tail

    names = re.split(r"[.:]+", counter)[-2:]
    counter_names = tuple(map(_letters_and_digits, names))
    # assert.equal не называет соседа Receipt.equal, но сам может быть целью.
    if (owner and len(names) == 2 and method == names[-1]
            and _letters_and_digits(owner.rpartition(".")[-1]) != counter_names[0]):
        callee = ""

    def result_access(match):
        # В Invoice.length переменная может совпасть с владельцем метода,
        # а в Other.exportRows.length важен сам адрес перед свойством.
        base, _, prop = match.group().rpartition(".")
        if (prop in _SIZE_PROPERTIES and _letters_and_digits(prop) != counter_names[-1]
                and _letters_and_digits(base.rpartition(".")[-1]) in counter_names
                and not _CALL.match(expression, match.end())):
            return base
        return match.group()

    tail = re.sub(r"\?\.\s*(?=\()", "", tail)  # Не теряем вызов fn?.(arg).
    tail = _CHECK_LITERAL.sub(_literal_address, tail)
    expression = ".".join(part.strip() for part in tail.replace("?.", ".").split("."))
    return callee, _symbols(expression).code.sub(result_access, expression)


def _function_mentions(text: str, *, bare_only: bool):
    """Имя функции или метода, без владельца и компонентов пути к файлу."""
    component = _symbols(text).component
    for word in re.finditer(r"\S+", text):
        token = word.group()
        path = "/" in token or "\\" in token
        for match in component.finditer(token):
            start, end = match.span()
            if _path_part(token, match) or (bare_only and start and token[start - 1] in ".:"):
                continue
            call = bool(_CALL.match(text, word.start() + end))
            if not call:
                if path or (start and _SCRIPT_EXTENSION.fullmatch(token, start - 1, end)):
                    continue
                if token.startswith((".", ":"), end) and component.match(token, end + 1):
                    continue
            yield match.group(), call


def _keys(*parts: str, query: bool = False) -> set[str]:
    raw = " ".join(parts)
    text = raw.casefold()
    words = set(_WORD.findall(text)) - _STOP
    symbols = _symbols(text)
    codes = set(symbols.code.findall(text))
    # client.refresh_token и refresh_token.json содержат целое имя;
    # внутри самого refresh_token_extra подстроки не выделяем.
    qualified = {code for code in codes if "." in code or ":" in code}
    components = {part for code in qualified for part in re.split(r"[.:]+", code) if symbols.code.fullmatch(part)}
    variants = set()
    if not query:
        variants.update(_variant_key(code) for code in codes | components)
        for name in symbols.name.findall(raw):
            if (len(name) <= 128 and name.isalnum() and name != name.lower()
                    and (pieces := _name_parts(name))):
                variants.add("camel:" + "_".join(pieces))
    return ({"word:" + w for w in words} | {_root(w) for w in words}
            | {"code:" + code for code in codes | components} | variants)


def _identifiers(*parts: str) -> set[str]:
    return ({"id:" + s for s in parts if s}
            | {"fold:" + s.casefold() for s in parts if s != s.casefold()})


def source_token(source: str, field: str | None = None, value: str | None = None) -> str:
    # Байты метки, не основа слова и не имя файла без директории.
    return "src:" + sha256(canonical([source, field, value]).encode()).hexdigest()


def source_spellings(query: str, case_sensitive: bool) -> dict[str, int]:
    """Полный адрес, а не неупорядоченное множество слов.

    Разрешаем скопированный Windows-путь, но не схлопываем директории, не
    раскрываем симлинки и не переносим регистр ОС читателя на чужой источник.
    """
    forms = {query: 2}
    if "://" not in query:
        forms.setdefault(query.replace("\\", "/"), 1)
        forms.setdefault(query.replace("/", "\\"), 1)
    if not case_sensitive:
        for name in list(forms):
            forms.setdefault(name.casefold(), 0)
    return forms


def explicit_name(query: str) -> bool:
    """В next_step близость текста не заменяет совпадение явного имени или расширения."""
    symbols = _symbols(query)
    return bool(symbols.code.search(query) or query.startswith(".")
                or any(_name_parts(name) for name in symbols.name.findall(query)))


def _qualified_name(query: str, *, standalone: bool = True) -> str | None:
    """Адресуем одно полное имя. Обычное слово считаем функцией только при явном вызове."""
    name = query[:-2] if query.endswith("()") else query.removesuffix("?")
    symbols = _symbols(name)
    if ("." in name or ":" in name) and symbols.code.fullmatch(name):
        return name
    if (standalone or query.endswith("()")) and symbols.component.fullmatch(name) and (
            query.endswith("()") or symbols.code.fullmatch(name) or (symbols.name.fullmatch(name) and _name_parts(name))):
        return name
    return None


def single_name(query: str) -> bool:
    """Запрос целиком адресует один идентификатор, а не вопрос с упоминанием кода."""
    return bool(_qualified_name(query) or (query.startswith(".") and _WORD.fullmatch(query[1:])))


def attempt_keys(row: dict, *, tokens=_keys) -> set[str]:
    source = row.get("source", "")
    return tokens(row["id"], row["text"], row.get("result", ""), row.get("retry_when", ""), source) | (
        _identifiers(row["id"], source))


def document(packet: dict, *, tokens=_keys) -> tuple[set[str], set[str], dict[str, set[str]]]:
    """Один набор полей и для инвертированного индекса, и для повторного чтения."""
    task = packet["task"]
    title = tokens(task["title"], task["objective"])
    keys = title | tokens(task["result"], task["next_step"]) | _identifiers(task["id"])
    for meta in (task.get("rule", {}), task.get("origin", {})):
        values = [meta[k] for k in ("key", "source", "id", "wing", "room") if isinstance(meta.get(k), str)]
        keys.update(tokens(*values, meta.get("scope", ""), meta.get("reason", "")), _identifiers(*values))
    claims = defaultdict(set)
    for row in packet["claims"]:
        claims[row["id"]].update(tokens(row["id"], row["text"], row.get("scope", ""), row.get("test", "")),
                                 _identifiers(row["id"]))
    for row in packet["evidence"]:
        claims[row["claim"]].update(tokens(row["id"], row["source"], row["text"]),
                                    _identifiers(row["id"], row["source"]))
        keys.add(source_token(row["source"]))
        # Массовый пересмотр описывает замену, а не содержимое каждой старой записи.
        check = row.get("verification")
        if check and not check.get("pending") and check["verdict"] != "changed":
            claims[row["claim"]].update(tokens(check.get("reason", ""), check.get("version", "")))
    for row in packet["attempts"] + packet["experiments"]:
        terms = attempt_keys(row, tokens=tokens)
        for key in row["hypotheses"]:
            claims[key].update(terms)
    for terms in claims.values():
        keys.update(terms)
    return keys, title, claims


def _concepts(semantic: bool | list[list[str]], question: str | None):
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
                if not (_WORD.fullmatch(name) or _symbols(name).code.fullmatch(name)):
                    raise ValueError("a concept alias must be a word or code")
            if len({s.casefold() for s in names}) != len(names):
                raise ValueError("duplicate concept alias")
            yield names
    for group in _CONCEPTS:
        yield group.split()
    # Расширяем только вопрос. Исходные термы индекса, адреса и имена кода
    # остаются буквальными. Обе формы занимают один слот, как обычные синонимы.
    if question and not _symbols(question).code.search(question) and re.search(r"\s", question):
        for word in _WORD.findall(question):
            if not re.fullmatch(r"[a-z]{4,}s", word) or word.endswith(("ss", "is", "us", "ics")):
                continue
            if word.endswith("ies"):
                yield word, word[:-3] + "y"
            elif word.endswith(("ches", "shes", "sses", "xes", "zzes")):
                yield word, word[:-2]
            else:
                yield word, word[:-1]


def _alias(word: str) -> str:
    word = word.strip().casefold()
    return "code:" + word if _symbols(word).code.fullmatch(word) else _root(word)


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
                 encoder_dir: str | Path | None = None, full_scan: bool = False, require_match: bool = False,
                 for_use: bool = False, case_sensitive: bool = True):
        self.query = query
        self.case_sensitive = case_sensitive
        self.focus_has_path = False
        self.paths = {}
        if for_use and query and ("/" in query or "\\" in query):
            self.paths = source_spellings(query, case_sensitive)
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
        self.path_token = None
        if query and (self.terms or (_WORD.search(query) and (
                "/" in query or "\\" in query or not re.search(r"\s", query)))):
            self.terms["fold:" + query.casefold()] = ("id", 1)
            self.terms["id:" + query.casefold()] = ("id", 1)
            self.terms["id:" + query] = ("id", 2)
            if "/" in query or "\\" in query or "." in query:
                # Ровно записанная метка. Относительные пути не разрешаем через файловую систему.
                self.path_token = source_token(query)
                self.terms[self.path_token] = ("id", 2)
        for spelling in self.paths:
            self.terms.setdefault("id:" + spelling, ("id", 1))
            if not case_sensitive:
                self.terms.setdefault("fold:" + spelling.casefold(), ("id", 1))
        originals = set(self.terms)
        active_groups = []
        for group in _concepts(semantic, query if for_use and not self.paths else None):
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
            for token in _symbols(query).name.findall(query):
                if token != query:
                    self._expand_name(token)
        if not focus and not self.terms and not (query and require_match):
            raise ValueError("context needs search terms or a task_id")
        # Имя с владельцем — адрес даже в обычном context. Не склеиваем
        # владельца и метод из разных упоминаний, полей или строк.
        self.qualified = _qualified_name(query, standalone=for_use) if query else None
        self.component = bool(self.qualified and "." not in self.qualified and ":" not in self.qualified)
        self.replacement = None
        if focus and self.component and query == self.qualified == focus["title"]:
            self.replacement = focus.get("superseded_by")
        self._variant = None
        if self.qualified and semantic is not False:
            self._variant = _variant_key(self.qualified)
            self.terms[self._variant] = (self._variant, 3)
        self.require_match = require_match or self.qualified is not None
        self.suffix = None
        if self.require_match:
            text = self.qualified or text
            self._prepare_match(text)
            if active_groups and (alias := _alias(text)) in self.terms:
                # Короткий синоним (например, db) тоже может быть целым запросом.
                self._anchors.add(self.terms[alias][0])
        self.vectors = None
        if encoder_dir is not None and semantic is not False and not (query and single_name(query)):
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

    def _prepare_match(self, text: str) -> None:
        """Считаем понятия запроса, а не все словоформы и синонимы."""
        self._anchors = {"id"}
        self._content: set[str] = set()
        self._minimum = 1
        lower = text.casefold()
        if lower.startswith(".") and _WORD.fullmatch(lower[1:]):
            return  # Одного расширения мало, даже если его нашли в имени файла.
        if (code := "code:" + lower) in self.terms:
            self._anchors.add(self.terms[code][0])
        if self.qualified:
            return  # Только целый код, его явный алиас или вариант написания.
        if "/" in lower or "\\" in lower:
            # В свободном тексте индекс не хранит порядок каталогов. Требуем
            # и компоненты, и имя файла целиком, даже если его основа — стоп-слово.
            directory, _, name = lower.replace("\\", "/").rpartition("/")
            # Пробелы внутри пути допустимы. Текст вопроса после расширения
            # не является частью имени.
            if end := re.search(r"\.[^\W_]+(?=\s|$)", name):
                name = name[:end.end()]
            if not _keys(name, query=True):
                return  # Остаётся только точная метка: одних каталогов мало.
            if name.startswith(".") and _WORD.fullmatch(name[1:]):
                # Скрытый файл в тексте пути — не одноимённое расширение.
                self.suffix = name
            self._content = {self.terms[key][0] for key in _keys(directory, name, query=True)
                             if key.startswith(("word:", "code:")) and key in self.terms}
            self._minimum = max(2, len(self._content))
            return
        self._anchors.update(self.terms["code:" + code][0] for code in _symbols(lower).code.findall(lower))
        self._anchors.update(self.terms[key][0] for key in self.explicit_names if key in self.terms)
        if self.explicit_names and single_name(text):
            return  # В строгом режиме read summary не заменяет явный метод read_summary.
        if " " in (phrase := re.sub(r"[ \t\u00a0]+", " ", text)):
            self._anchors.add(_alias(phrase))  # Например, refresh token → refreshToken.
        words = set(_WORD.findall(lower)) - _FUNCTION_WORDS
        if _WORD.fullmatch(lower) and lower in words and not _name_parts(text):
            self.suffix = "." + lower
        self._content = {self.terms["word:" + w][0] for w in words if len(w) >= 3 and not w.isdigit()}
        # Одного понятия достаточно лишь для одиночного запроса. Для фразы
        # нужно не менее половины понятий, но не больше трёх даже в длинном вопросе.
        count = len(self._content)
        self._minimum = 1 if count <= 1 else min(3, max(2, (count + 1) // 2))

    def _without_suffix(self, *parts: str) -> set[str]:
        def drop(match):
            code = match.group()
            base, _, suffix = code.rpartition(".")
            # Уточнение после точки может быть целым методом Class.readSummary.
            if "." + suffix.casefold() == self.suffix and not _name_parts(suffix):
                return base
            return code

        text = " ".join(parts)
        return _keys(_symbols(text).code.sub(drop, text))

    def check_variant(self, keys: set[str]) -> bool:
        return self.component or (self._variant in keys and "code:" + self.qualified.casefold() not in keys)

    def path_evidence(self, packet: dict) -> tuple[int, list[dict]]:
        """Из разных написаний допускаем только лучшее внутри одной задачи."""
        choices = defaultdict(list)
        for obs in packet["evidence"]:
            name = obs["source"]
            if name in self.paths:
                choices[self.paths[name]].append(obs)
            elif not self.case_sensitive and name.casefold() in self.paths:
                choices[0].append(obs)
        best = max(choices, default=-1)
        return best, choices[best]

    def _mention_level(self, code: str, *, target: str | None = None) -> int:
        target = target or self.qualified
        if target == code:
            return 3
        if target.casefold() == code.casefold():
            return 1
        if not self._variant or _variant_key(target) != _variant_key(code):
            return 0
        # Ключ сохраняет разделители владельцев и крайние $/_. Внутри каждой
        # части допускаем только настоящие границы слов, а не car_pet ↔ carpet.
        expected = re.split(r"[.:]+", target)
        actual = re.split(r"[.:]+", code)
        level = 2
        for left, right in zip(expected, actual, strict=True):
            if left.casefold() != right.casefold():
                parts = _name_parts(left.strip("$_"))
                if max(len(left), len(right)) > 128 or not parts or parts != _name_parts(right.strip("$_")):
                    return 0
            elif left != right:
                level = 1
        return level

    def _component_levels(self, fields, anchor: int) -> tuple[set[int], bool]:
        # Короткая запись может опровергнуть совпадение, но владелец метода
        # должен быть назван целиком в заголовке или в этом же тезисе.
        member = re.split(r"[.:]+", self.qualified)[-1]
        identity = _letters_and_digits(member)
        levels = set()
        other_call = False
        for field in fields:
            for name, call in _function_mentions(field, bare_only=not self.component):
                if _letters_and_digits(name) != identity:
                    other_call |= call
                    continue
                level = self._mention_level(name, target=member)
                if anchor or not level:
                    levels.add(min(anchor, level))
        return levels, other_call

    def _qualified_levels(self, fields) -> tuple[set[int], bool]:
        # Ноль отмечает другое обращение к владельцу или методу. Постороннее
        # свойство результата (например, typeof value.then) не задаёт адрес.
        levels, other_call = set(), False
        owner, member = map(_letters_and_digits, re.split(r"[.:]+", self.qualified)[-2:])
        for field in fields:
            for match in _symbols(field).code.finditer(field):
                code = match.group()
                if ("." not in code and ":" not in code) or _path_part(field, match):
                    continue
                if level := self._mention_level(code):
                    levels.add(level)
                    continue
                # Метка перед адресом (status:Class.method, ok-Class.method)
                # не отвергает точный замер, но сама по себе его не заменяет.
                prefix = code.partition(".")[0]
                split = max(prefix.rfind("-"), prefix.rfind(":"))
                if split > 0 and self._mention_level(code[split + 1:]):
                    continue
                other, method = re.split(r"[.:]+", code)[-2:]
                # У файла и класса часто совпадает имя (Orders.ts и Orders.enqueue).
                if (member == _letters_and_digits(method)
                        or (owner == _letters_and_digits(other) and not _SCRIPT_EXTENSION.search(code))):
                    levels.add(0)
                elif _CALL.match(field, match.end()):
                    other_call = True
        return levels, other_call

    def _mention_levels(self, *fields: str, anchor: int | None = None) -> set[int]:
        if self.component:
            levels, other_call = self._component_levels(fields, 3)
        else:
            levels, other_call = self._qualified_levels(fields)
            if anchor is not None:
                short, extra_call = self._component_levels(fields, anchor)
                levels.update(short)
                other_call |= extra_call
        # Посторонний вызов не заимствует имя из заголовка. При явном
        # упоминании цели допускаем окружающую проверку assert.equal(...).
        if other_call and not levels:
            levels.add(0)
        return levels

    def _qualified_tokens(self, *fields: str) -> set[str]:
        if any(self._mention_levels(*fields)):
            return {"code:" + self.qualified.casefold()}
        return set()

    def _observation_levels(self, obs: dict, anchor: int, *, bound: bool) -> set[int]:
        # Проверка переменной получает адрес от своего вывода. Сам адрес
        # источника и соседние имена в тексте сохраняют приоритет.
        levels = self._mention_levels(obs["id"], obs["source"], anchor=anchor)
        fields = (obs["text"],)
        if bound:
            counter = self.qualified if obs["stance"] == "contradicts" else None
            fields = _value_check(obs["text"], counter=counter) or fields
        levels.update(self._mention_levels(*fields, anchor=anchor))
        return levels

    def names_another_method(self, observation: dict) -> bool:
        if not self.qualified:
            return False
        # Повторный отбор уже установил связь по тезису и источнику.
        levels = self._observation_levels(observation, 3, bound=True)
        return bool(levels) and max(levels) < (2 if self.case_sensitive else 1)

    def qualified_evidence(self, packet: dict) -> tuple[str, list[dict]]:
        """Буквальный источник, имя без окончания, затем упоминания по одному."""
        observations = packet["evidence"]
        for kind, source in (("source", self.query), ("symbol_source", self.qualified)):
            direct = [obs for obs in observations if obs["source"] == source]
            if direct:
                return kind, direct

        task = packet["task"]
        title = self._mention_levels(task["title"], task["objective"])
        subject = max(title) if title and 0 not in title else 0
        claims = {row["id"]: self._mention_levels(row["id"], row["text"], row.get("scope", ""),
                                                   row.get("test", ""), anchor=subject) for row in packet["claims"]}
        named = defaultdict(list)
        generic = []
        for obs in observations:
            claim = claims[obs["claim"]]
            explicit = bool(claim) and 0 not in claim
            anchor = max(claim) if explicit else subject
            levels = self._observation_levels(obs, anchor, bound=explicit)
            mentions = [group for group in (levels, claim) if group]
            if not mentions:
                generic.append(obs)
                continue
            # В замере могут сравниваться две функции. Хотя бы одна сторона
            # должна указать цель однозначно, другая не может ей противоречить.
            if all(0 in group for group in mentions):
                continue
            if level := min(max(group) for group in mentions):
                named[level, bool(levels)].append(obs)
        if named:
            best = max(named)
            return _SYMBOL[best[0]], named[best]
        # Если метод известен только из заголовка, допустимы общие замеры
        # этой задачи, но не замеры, явно подписанные другим методом.
        if subject and generic:
            return _SYMBOL[subject], generic
        # По старому ID и полному заголовку можно перейти к исправлению.
        # У него свои замеры. Явное соседнее имя не наследует адрес.
        if task["id"] == self.replacement and not title:
            note = [obs for obs in generic if obs["claim"] == "note"]
            if note:
                return "replacement", note
        return "different_symbol", []

    def named_evidence(self, packet: dict) -> tuple[str, list[dict]]:
        """Для имени замера или тезиса не заимствуем среду соседнего источника."""
        expected = self.query.casefold()
        parts = _name_parts(self.query) if self.explicit_names else []

        def level(*fields):
            best = 0
            text = " ".join(fields)
            for name in _symbols(text).component.findall(text):
                if name == self.query:
                    return 3
                if name.casefold() == expected:
                    best = max(best, 1)
                elif parts and _name_parts(name) == parts:
                    best = 2
            return best

        claims = {row["id"]: level(row["id"], row["text"], row.get("scope", ""), row.get("test", ""))
                  for row in packet["claims"]}
        task = packet["task"]
        named = defaultdict(list)
        generic = []
        for obs in packet["evidence"]:
            direct = level(obs["id"], obs["source"], obs["text"])
            match = direct or claims[obs["claim"]]
            if match:
                named[match, bool(direct)].append(obs)
            else:
                generic.append(obs)
        if named:
            best = max(named)
            return _SYMBOL[best[0]], named[best]
        return _SYMBOL[level(task["title"], task["objective"])], generic

    def matches(self, keys: set[str], similarity: float | None, packet: dict | None = None) -> bool:
        if self.qualified and packet is not None and self.check_variant(keys):
            if self.component and self.terms.keys().isdisjoint(keys):
                return False
            if "code:" + self.qualified.casefold() in document(packet, tokens=self._qualified_tokens)[0]:
                return True
            if self.component:
                return False
        if similarity is not None:  # Уже прошла порог Similarities для всего пространства.
            return True
        if not self.require_match:
            return not self.terms.keys().isdisjoint(keys)
        if self.suffix and packet is not None:
            # В старом индексе слово и расширение дают один и тот же токен.
            # Проверяем наличие отдельного упоминания, не меняя вес в ранжировании.
            keys = keys & document(packet, tokens=self._without_suffix)[0]
        found = {self.terms[key][0] for key in self.terms.keys() & keys}
        return not self._anchors.isdisjoint(found) or len(self._content & found) >= self._minimum

    def score(self, keys: set[str]) -> tuple[int, bool, int, int]:
        scores = {}
        for term in self.terms.keys() & keys:
            slot, weight = self.terms[term]
            scores[slot] = max(weight, scores.get(slot, 0))
        return scores.get("id", 0), not self.explicit_names.isdisjoint(keys), len(scores), sum(scores.values())

    @staticmethod
    def relevance(lexical: tuple, similarity: float | None) -> float:
        _, _, coverage, strength = lexical
        return 3 * coverage + strength + 12 * (similarity or 0)

    def rank(self, relation: str, same_version: bool, hits: set[str], title: set[str],
             seq: int, similarity: float | None, *, superseded: bool = False) -> tuple:
        priority = {"focus": 3, "linked": 2, "search": 1}[relation]
        exact_path = relation == "search" and self.path_token in hits
        lexical = self.score(hits)
        if self.vectors is not None:
            exact, explicit, _, _ = lexical
            relevance = self.relevance(lexical, similarity)
            return (priority, exact_path, exact, same_version, explicit, relevance,
                    self.score(title), not superseded, seq)
        # При равном совпадении отзыв записан позже замены, но не должен её вытеснять.
        return priority, exact_path, same_version, lexical, self.score(title), not superseded, seq
