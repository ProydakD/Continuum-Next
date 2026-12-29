"""Сверка текста определения Python без импорта модуля и исполнения его кода."""
from __future__ import annotations

import ast
from bisect import bisect_left
import codecs
from hashlib import sha256
from io import BytesIO, StringIO
import keyword
import tokenize
from typing import NamedTuple
import unicodedata
import warnings

from .ledger import canonical
from .watch_file import FileSnapshot

ALGORITHM = "continuum.python-definition/1"
MAX_BYTES = 1024 * 1024
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


class Definition(NamedTuple):
    start: int
    end: int
    digest: str


def validate_symbol(symbol: str) -> None:
    parts = symbol.split(".")
    if (len(parts) > 2 or unicodedata.normalize("NFKC", symbol) != symbol
            or any(not part.isidentifier() or keyword.iskeyword(part) for part in parts)):
        raise ValueError("expected a Python function or Class.method")


def _scope(body: list) -> dict:
    """Условное определение может перекрыть прямое. В чужую область имён не входим."""
    direct = set(body)
    pending = list(body)
    names = {}
    while pending:
        node = pending.pop()
        if isinstance(node, (*_FUNCTIONS, ast.ClassDef)):
            names[node.name] = node if node in direct and node.name not in names else None
        elif isinstance(node, (ast.stmt, ast.ExceptHandler, ast.match_case)):
            pending.extend(ast.iter_child_nodes(node))
    return names


def _decorators(text: str) -> list[int]:
    # В многострочном @(...) координаты AST указывают на выражение, а не на @.
    lines = []
    first = True
    for token in tokenize.generate_tokens(StringIO(text).readline):
        if token.type == tokenize.NEWLINE:
            first = True
        elif token.type not in (tokenize.NL, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT):
            if first and token.string == "@":
                lines.append(token.start[0])
            first = False
    return lines


def _parse(raw: bytes) -> tuple[ast.Module, str]:
    raw = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    encoding, _ = tokenize.detect_encoding(BytesIO(raw).readline)
    if codecs.lookup(encoding).name not in ("utf-8", "utf-8-sig"):
        raise ValueError("unsupported source encoding")
    text = raw.decode(encoding)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        warnings.simplefilter("ignore", DeprecationWarning)
        module = ast.parse(text)
        # parse пропускает часть ошибок, например повторяющиеся аргументы.
        compile(module, "<watch>", "exec", dont_inherit=True)
    return module, text


def _selected(module: ast.Module, symbols: frozenset[str]) -> dict:
    names = _scope(module.body)
    classes = {}
    selected = {}
    for symbol in symbols:
        owner, dot, method = symbol.partition(".")
        if owner not in names:
            continue
        node = names[owner]
        if dot and node is not None:
            if not isinstance(node, ast.ClassDef):
                continue
            if owner not in classes:
                classes[owner] = _scope(node.body)
            if method not in classes[owner]:
                continue
            node = classes[owner][method]
        if node is None or isinstance(node, _FUNCTIONS):
            selected[symbol] = node
    return selected


def _definitions(raw: bytes, symbols: frozenset[str]) -> dict[str, Definition | None]:
    module, text = _parse(raw)
    lines = text.split("\n")
    decorators = None
    definitions = {}
    for name, node in _selected(module, symbols).items():
        if node is None:
            definitions[name] = None
            continue
        start = node.decorator_list[0].lineno if node.decorator_list else node.lineno
        if node.decorator_list and not lines[start - 1].lstrip(" \t\f").startswith("@"):
            if decorators is None:
                decorators = _decorators(text)
            index = bisect_left(decorators, node.lineno) - len(node.decorator_list)
            if index < 0:
                raise ValueError("incomplete decorator range")
            start = decorators[index]
        segment = "\n".join(lines[start - 1:node.end_lineno])
        definitions[name] = Definition(start, node.end_lineno, sha256(segment.encode()).hexdigest())
    return definitions


def snapshot(source: FileSnapshot, symbols: frozenset[str], cache: dict, stats: dict) -> tuple[dict, str | None]:
    if source.raw is None:
        return {}, source.error
    if len(source.raw) > MAX_BYTES:
        return {}, "file_too_large"
    key = ALGORITHM, source.sha256, symbols
    if key in cache:
        stats["cache_hits"] += 1
        return cache[key], None
    stats["parses"] += 1
    try:
        definitions = _definitions(source.raw, symbols)
    except (SyntaxError, ValueError, OverflowError, RecursionError, tokenize.TokenError):
        return {}, "invalid_python"
    # Максимум 64 файла в манифесте. Храним только координаты и хеши выбранных определений.
    if len(cache) >= 64:
        cache.pop(next(iter(cache)))
    cache[key] = definitions
    return definitions, None


def measure(snapshot: tuple[dict, str | None], spec: dict) -> dict:
    definitions, error = snapshot
    symbol = spec["symbol"]
    definition = definitions.get(symbol)
    if definition is None:
        reason = error or ("definition_ambiguous" if symbol in definitions else "definition_missing")
        return dict(algorithm=ALGORITHM, state="unavailable", reason=reason)
    # Адрес входит в основание, а положение в файле — только в отчёт.
    basis = [ALGORITHM, spec["path"], symbol, spec["conditions"], definition.digest]
    return dict(algorithm=ALGORITHM, state="measured", start_line=definition.start, end_line=definition.end,
                observed={"sha256": sha256(canonical(basis).encode()).hexdigest()})
