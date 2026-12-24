"""Статическая проекция аргумента из ограниченного подмножества ESM. Код проекта не исполняется."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tree_sitter import Node


class Unknown(ValueError):
    """Отказ от узкой привязки, не отрицательный результат наблюдения."""


_EXTENSIONS = (".js", ".mjs", ".ts", ".mts")
_FUNCTIONS = ("function_declaration", "function_expression", "arrow_function")


@lru_cache(maxsize=2)
def _language(typescript: bool):
    try:
        from tree_sitter import Language
        if typescript:
            from tree_sitter_typescript import language_typescript as language
        else:
            from tree_sitter_javascript import language
    except ImportError as exc:
        raise Unknown("ast_unavailable") from exc
    return Language(language())


def parse(name: str, raw: bytes) -> Node:
    language = _language(name.endswith((".ts", ".mts")))
    from tree_sitter import Parser
    try:
        raw.decode()
        node = Parser(language).parse(raw).root_node
    except ValueError as exc:
        raise Unknown("parse_error") from exc
    if node.has_error:
        raise Unknown("parse_error")
    return node


def _children(node: Node) -> list[Node]:
    return [child for child in node.named_children if child.type != "comment"]


def _get(node: Node, field: str) -> Node:
    child = node.child_by_field_name(field)
    if child is None:
        raise Unknown("missing_" + field)
    return child


def _name(node: Node) -> str:
    value = node.text.decode()
    if node.type == "string":
        value = value[1:-1]
    elif node.type not in ("identifier", "property_identifier", "shorthand_property_identifier_pattern"):
        raise Unknown("dynamic_key")
    if not value or "\\" in value or any(ord(char) < 32 for char in value):
        raise Unknown("unsupported_literal")
    return value


def location(name: str, node: Node) -> dict:
    return {"path": name, "line": node.start_point.row + 1,
            "range_bytes": [node.start_byte, node.end_byte]}


def _define(scope: dict, name: str, value) -> None:
    if name in scope:
        raise Unknown("ambiguous_binding")
    scope[name] = value


@dataclass
class Module:
    name: str
    local: dict = field(default_factory=dict)
    exports: dict = field(default_factory=dict)
    stars: list[str] = field(default_factory=list)
    initializers: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Function:
    module: str
    node: Node


@dataclass(frozen=True)
class Read:
    path: tuple[str, ...]
    site: dict | None = None


def _bind(scope: dict, pattern: Node, value, name: str, accessed: set) -> None:
    if pattern.type == "required_parameter":
        if pattern.child_by_field_name("value"):
            raise Unknown("default_value")
        pattern = _get(pattern, "pattern")
    if pattern.type in ("identifier", "shorthand_property_identifier_pattern"):
        _define(scope, _name(pattern), value)
        return
    if pattern.type != "object_pattern" or not isinstance(value, Read):
        raise Unknown("unsupported_binding")
    accessed.add(value.path)
    for part in _children(pattern):
        key = _get(part, "key") if part.type == "pair_pattern" else part
        target = _get(part, "value") if part.type == "pair_pattern" else part
        _bind(scope, target, Read((*value.path, _name(key)), location(name, key)), name, accessed)


def _reference(name: str, value: Node):
    if value.type in _FUNCTIONS:
        return Function(name, value)
    if value.type == "identifier":
        return _name(value)
    if value.type in ("string", "number", "true", "false", "null"):
        return None  # Не принимать строковый литерал за одноимённый символ.
    raise Unknown("non_static_initializer")


def imports(statement: Node) -> dict[str, str]:
    result = {}
    if any(c.type == "import_attribute" for c in statement.children):
        raise Unknown("unsupported_import_attributes")
    if any(c.type == "type" for c in statement.children):
        raise Unknown("type_only_import")
    for clause in _children(statement):
        if clause.type != "import_clause":
            continue
        for part in _children(clause):
            if part.type == "identifier":
                _define(result, _name(part), "default")
            elif part.type == "named_imports":
                for spec in _children(part):
                    if any(c.type == "type" for c in spec.children):
                        raise Unknown("type_only_import")
                    original = _get(spec, "name")
                    alias = spec.child_by_field_name("alias") or original
                    _define(result, _name(alias), _name(original))
            else:
                raise Unknown("unsupported_import")
    return result


class Project:
    def __init__(self, root: Path):
        self.root = root.resolve(strict=True)
        self.files: dict[str, str] = {}
        self.modules: dict[str, Module] = {}
        self.execution: list[Module] = []
        self.accessed = set()
        self.requires_resolution_check = False
        self.steps = 0

    def _path(self, name: str) -> Path:
        parts = PurePosixPath(name).parts
        if (not parts or any(token in name for token in ("\\", ":", "\x00"))
                or any(part.startswith(".") or part == "/" for part in parts)
                or PurePosixPath(name).as_posix() != name or name.startswith("/")):
            raise Unknown("outside_project")
        path = self.root.joinpath(*parts)
        resolved = path.resolve()
        if resolved != path or not resolved.is_relative_to(self.root):
            raise Unknown("outside_project")
        return path

    def read(self, name: str) -> Node:
        path = self._path(name)
        if path.suffix not in _EXTENSIONS or name.endswith((".d.ts", ".d.mts")):
            raise Unknown("unsupported_module")
        if not path.is_file():
            raise Unknown("missing_module")
        if len(self.files) >= 64:
            raise Unknown("module_limit")
        with path.open("rb") as stream:
            raw = stream.read(262145)
        if len(raw) > 262144:
            raise Unknown("source_too_large")
        self.files[name] = sha256(raw).hexdigest()
        return parse(name, raw)

    def dependency(self, name: str, specifier: str) -> str:
        if (not specifier.startswith(("./", "../")) or specifier.endswith("/")
                or any(c in specifier for c in ("//", "%", "?", "#"))):
            raise Unknown("external_import")
        parts = list(PurePosixPath(name).parent.parts)
        for part in specifier.split("/"):
            if part == "..":
                if not parts:
                    raise Unknown("outside_project")
                parts.pop()
            elif part != ".":
                parts.append(part)
        path = "/".join(parts)
        if not PurePosixPath(path).suffix:
            self.requires_resolution_check = True
            choices = [path + ext for ext in _EXTENSIONS if self._path(path + ext).is_file()]
            if len(choices) != 1:
                raise Unknown("ambiguous_import" if choices else "missing_module")
            path = choices[0]
        self.load(path)
        return path

    def load(self, name: str) -> Module:
        if name in self.modules:
            return self.modules[name]
        program = self.read(name)
        module = self.modules[name] = Module(name)
        stack = [program]
        while stack:
            node = stack.pop()
            if node.type == "import":
                raise Unknown("dynamic_import")
            stack.extend(node.named_children)
        for item in _children(program):
            exported = item.type == "export_statement"
            source = item.child_by_field_name("source")
            dep = self.dependency(name, _name(source)) if source else None
            if item.type == "import_statement":
                for alias, original in imports(item).items():
                    _define(module.local, alias, (dep, original))
                continue
            default = exported and any(c.type == "default" for c in item.children)
            if exported:
                if any(c.type == "type" for c in item.children):
                    raise Unknown("type_only_export")
                clause = next((c for c in _children(item) if c.type == "export_clause"), None)
                if clause:
                    for spec in _children(clause):
                        if any(c.type == "type" for c in spec.children):
                            raise Unknown("type_only_export")
                        original = _get(spec, "name")
                        alias = spec.child_by_field_name("alias") or original
                        ref = (dep, _name(original)) if dep else _name(original)
                        _define(module.exports, _name(alias), ref)
                    continue
                if dep and any(c.type == "*" for c in item.children):
                    module.stars.append(dep)
                    continue
                value = item.child_by_field_name("value")
                if default and value:
                    ref = _reference(name, value)
                    if isinstance(ref, str) and ref not in module.local:
                        raise Unknown("forward_initializer")
                    _define(module.exports, "default", ref)
                    if value.type != "function_expression":
                        module.initializers[None] = ref
                    continue
                item = _get(item, "declaration")
            if item.type == "function_declaration":
                declarations = [(_name(_get(item, "name")), Function(name, item))]
            elif item.type == "lexical_declaration" and _get(item, "kind").type == "const":
                declarations = []
                for binding in _children(item):
                    value = _get(binding, "value")
                    ref = _reference(name, value)
                    if isinstance(ref, str) and ref not in module.local:
                        raise Unknown("forward_initializer")
                    declarations.append((_name(_get(binding, "name")), ref))
            elif item.type in ("type_alias_declaration", "interface_declaration", "empty_statement"):
                continue
            else:
                raise Unknown("unsupported_module_statement")
            for key, ref in declarations:
                _define(module.local, key, ref)
                if item.type == "lexical_declaration":
                    module.initializers[key] = ref
                if exported:
                    _define(module.exports, "default" if default else key, key)
        self.execution.append(module)
        return module

    def _check_initialization(self) -> None:
        # Подмножество без top-level await: сначала зависимости в порядке DFS,
        # затем инициализаторы самого модуля. Объявления функций доступны заранее,
        # а const и значение export default EXPR — только после вычисления.
        pending = {(m.name, key) for m in self.execution for key in m.initializers}
        for owner in self.execution:
            for name, ref in owner.initializers.items():
                module = owner
                while isinstance(ref, (str, tuple)):
                    self.limit()
                    if isinstance(ref, str):
                        if (module.name, ref) in pending:
                            raise Unknown("uninitialized_import")
                        ref = module.local[ref]
                        if not isinstance(ref, tuple):
                            break  # Локальная ссылка вычислена при собственной инициализации.
                    else:
                        path, key = ref
                        module = self.modules[path]
                        if key == "default" and (path, None) in pending:
                            raise Unknown("uninitialized_import")
                        if key in module.exports:
                            ref = module.exports[key]
                        elif key != "default" and len(module.stars) == 1:
                            ref = (module.stars[0], key)
                        else:
                            raise Unknown("unresolved_symbol")
                pending.remove((owner.name, name))

    def resolve(self, module: Module, ref, depth: int = 0) -> Function:
        self.limit()
        if depth > 64:
            raise Unknown("cyclic_binding")
        if isinstance(ref, Function):
            return ref
        if isinstance(ref, str) and ref in module.local:
            return self.resolve(module, module.local[ref], depth + 1)
        if isinstance(ref, tuple):
            path, key = ref
            target = self.modules[path]
            if key in target.exports:
                return self.resolve(target, target.exports[key], depth + 1)
            if key != "default" and len(target.stars) == 1:
                return self.resolve(target, (target.stars[0], key), depth + 1)
        raise Unknown("unresolved_symbol")

    def limit(self) -> None:
        self.steps += 1
        if self.steps > 1024:
            raise Unknown("analysis_limit")

    def call(self, fn: Function, args: list, depth: int = 0) -> Read:
        self.limit()
        node = fn.node
        if depth > 24 or node.type not in _FUNCTIONS or any(c.type == "async" for c in node.children):
            raise Unknown("unsupported_function")
        params = node.child_by_field_name("parameters")
        params = _children(params) if params else [_get(node, "parameter")]
        scope = {}
        if len(args) > len(params):
            raise Unknown("missing_parameter")
        for index, param in enumerate(params):
            _bind(scope, param, args[index] if index < len(args) else None, fn.module, self.accessed)
        if node.type == "function_expression" and (inner := node.child_by_field_name("name")):
            scope.setdefault(_name(inner), fn)
        shadowed = set()

        def evaluate(expr: Node):
            self.limit()
            if expr.type == "identifier":
                key = _name(expr)
                if key in scope:
                    return scope[key]
                if key in shadowed:
                    raise Unknown("forward_initializer")
                return self.resolve(self.modules[fn.module], key)
            if expr.type in ("parenthesized_expression", "as_expression", "non_null_expression"):
                return evaluate(_children(expr)[0])
            if expr.type in ("member_expression", "subscript_expression"):
                base = evaluate(_get(expr, "object"))
                if not isinstance(base, Read):
                    raise Unknown("unrelated_object")
                self.accessed.add(base.path)
                if expr.type == "subscript_expression":
                    key = _get(expr, "index")
                    if key.type != "string":
                        raise Unknown("dynamic_key")
                else:
                    key = _get(expr, "property")
                return Read((*base.path, _name(key)), location(fn.module, key))
            if expr.type == "call_expression":
                callee = evaluate(_get(expr, "function"))
                if not isinstance(callee, Function):
                    raise Unknown("unresolved_call")
                values = [evaluate(arg) for arg in _children(_get(expr, "arguments"))]
                return self.call(callee, values, depth + 1)
            raise Unknown("unsupported_expression")

        body = _get(node, "body")
        if body.type == "statement_block":
            statements = _children(body)
            if not statements or statements[-1].type != "return_statement":
                raise Unknown("missing_return")
            bindings = []
            for stmt in statements[:-1]:
                if stmt.type != "lexical_declaration" or _get(stmt, "kind").type != "const":
                    raise Unknown("unsupported_control_flow")
                for binding in _children(stmt):
                    pattern = _get(binding, "name")
                    pending = [pattern]
                    while pending:
                        part = pending.pop()
                        if part.type in ("identifier", "shorthand_property_identifier_pattern"):
                            shadowed.add(_name(part))
                        pending.extend(_children(part))
                    bindings.append((pattern, _get(binding, "value")))
            for pattern, value in bindings:
                _bind(scope, pattern, evaluate(value), fn.module, self.accessed)
            returned = _children(statements[-1])
            if len(returned) != 1:
                raise Unknown("missing_return")
            body = returned[0]
        result = evaluate(body)
        if not isinstance(result, Read):
            raise Unknown("not_a_projection")
        return result

    def projection(self, module: str, symbol: str, argument: int) -> Read:
        entry = self.load(module)
        # Импорт может быть циклическим, но каждый именованный вход должен существовать.
        for current in self.modules.values():
            if any(isinstance(ref, str) and ref not in current.local for ref in current.exports.values()):
                raise Unknown("unresolved_symbol")
            for binding in (*current.local.values(), *current.exports.values()):
                if isinstance(binding, tuple):
                    self.resolve(current, binding)
        self._check_initialization()
        fn = self.resolve(entry, (module, symbol))
        result = self.call(fn, [None] * argument + [Read(())])
        if not result.path:
            raise Unknown("no_property")
        # Независимое разыменование способно бросить исключение, даже когда его значение не возвращается.
        if any(len(path) >= len(result.path) or path != result.path[:len(path)] for path in self.accessed):
            raise Unknown("unrelated_dereference")
        return result

    def tests(self, path: str, fn: Function) -> list[dict]:
        """Прямые вызовы функции в статически объявленных node:test. Не утверждаем успешность."""
        program = self.read(path)
        bindings = {}
        calls = []
        for stmt in _children(program):
            if stmt.type == "import_statement":
                dep = _name(_get(stmt, "source"))
                for alias, original in imports(stmt).items():
                    if dep == "node:test" and original in ("default", "test", "it"):
                        value = "node:test"
                    elif dep in ("node:assert", "node:assert/strict"):
                        value = "node:assert"
                    else:
                        module = self.load(self.dependency(path, dep))
                        value = self.resolve(module, (module.name, original))
                    _define(bindings, alias, value)
            elif stmt.type == "expression_statement":
                calls.extend(_children(stmt))
            else:
                raise Unknown("unsupported_test_statement")
        found = []
        for call in calls:
            if call.type != "call_expression" or bindings.get(_name(_get(call, "function"))) != "node:test":
                raise Unknown("unsupported_test_call")
            args = _children(_get(call, "arguments"))
            if len(args) != 2 or args[0].type != "string" or args[1].type != "arrow_function":
                raise Unknown("unsupported_test_callback")
            callback = args[1]
            if callback.child_by_field_name("parameter") or _children(_get(callback, "parameters")):
                raise Unknown("test_may_shadow_import")
            stack = [_get(callback, "body")]
            sites = []
            while stack:
                node = stack.pop()
                if node.type in (*_FUNCTIONS, "lexical_declaration", "variable_declaration",
                                 "class_declaration", "catch_clause", "with_statement", "import"):
                    raise Unknown("test_may_shadow_import")
                if node.type == "call_expression":
                    callee = _get(node, "function")
                    if callee.type == "identifier" and bindings.get(_name(callee)) == fn:
                        sites.append(location(path, callee))
                stack.extend(_children(node))
            if sites:
                found.append({"test": _name(args[0]), "site": sites[-1]})
        if len(found) != len({row["test"] for row in found}):
            raise Unknown("ambiguous_test")
        return found
