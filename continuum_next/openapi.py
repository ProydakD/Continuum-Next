"""Ограниченная проверка утверждения о проекции JSON-ответа, не валидатор всего API."""
from __future__ import annotations

import json
import os
import re
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple

from .ledger import canonical, require_text, unique_fields
from .privacy import contains_secret

ALGORITHM = "continuum.openapi/1"
MAX_BYTES = 16 * 1024 * 1024
_OPERATION = re.compile(
    r"(?:GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS|TRACE) /[^\s?#]* [1-5][0-9]{2} "
    r"application/(?:[\w.+-]+\+)?json"
)
_ANNOTATIONS = {"title", "description", "example", "examples", "deprecated", "default", "$comment", "readOnly"}
_ASSERTIONS = {"nonnegative_integer", "positive_integer", "integer", "number", "string", "boolean",
               "nullable", "nonnullable", "zero_allowed", "zero_forbidden", "enum", "description", "required"}
_SCALARS = {"integer", "number", "boolean", "string", "null"}
_NUMERIC = {"integer", "number"}


def _digest(value) -> str:
    return sha256(canonical(value).encode()).hexdigest()


def validate_fragment(spec: dict, keys: list) -> list:
    if not _OPERATION.fullmatch(spec["operation"]):
        raise ValueError("expected METHOD /route status application/json")
    if spec["assertion"] not in _ASSERTIONS:
        raise ValueError("unknown OpenAPI assertion")
    if not isinstance(keys, list) or not 1 <= len(keys) <= 32:
        raise ValueError("OpenAPI property must contain 1..32 exact keys")
    for key in keys:
        if require_text(key, "property", 500) != key or contains_secret(key):
            raise ValueError("invalid or sensitive OpenAPI property")
    return list(keys)


class Snapshot(NamedTuple):
    file_sha256: str | None
    document: dict | None
    error: str | None


def _number(raw: str) -> Decimal:
    # Не округляем границы к float (например, -0.9999999999999999999 к -1).
    if len(raw) > 256:
        raise ValueError("number too long")
    value = Decimal(raw)
    if not value.is_finite() or abs(value.adjusted()) > 512:
        raise ValueError("number outside supported range")
    return value


def _stamp(info) -> tuple:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def snapshot(path: Path | None, cache: dict, stats: dict) -> Snapshot:
    """Читаем заново даже при неизменном mtime. Никогда не используем старое дерево на ошибке."""
    try:
        if path is None or not path.is_file():
            return Snapshot(None, None, "file_unavailable")
        before = _stamp(path.stat())
        with path.open("rb") as stream:
            initial = _stamp(os.fstat(stream.fileno()))
            if initial[2] > MAX_BYTES:
                return Snapshot(None, None, "file_too_large")
            stats["physical_reads"] += 1
            raw = stream.read(MAX_BYTES + 1)
            # На Windows stat и fstat могут давать разный ctime одного и того же файла.
            if initial != _stamp(os.fstat(stream.fileno())) or before != _stamp(path.stat()) or len(raw) != initial[2]:
                return Snapshot(None, None, "file_changed")
    except (OSError, RuntimeError, ValueError):
        return Snapshot(None, None, "file_unavailable")
    digest = sha256(raw).hexdigest()
    if path.suffix.casefold() in (".yaml", ".yml"):
        return Snapshot(digest, None, "yaml_unsupported")
    key = ALGORITHM, digest
    if cached := cache.get(key):
        stats["cache_hits"] += 1
        return cached
    stats["parses"] += 1
    try:
        document = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_fields,
                              parse_constant=_number, parse_float=_number, parse_int=_number)
    except (ValueError, RecursionError, InvalidOperation):
        return Snapshot(digest, None, "invalid_json")
    if (not isinstance(document, dict) or not isinstance(document.get("openapi"), str)
            or not re.fullmatch(r"3\.[01]\.[0-9]+", document["openapi"])):
        return Snapshot(digest, None, "unsupported_openapi")
    if "jsonSchemaDialect" in document and (document["openapi"].startswith("3.0.") or
            document["jsonSchemaDialect"] != "https://spec.openapis.org/oas/3.1/dialect/base"):
        return Snapshot(digest, None, "unsupported_dialect")
    result = Snapshot(digest, document, None)
    if len(cache) >= 4:
        cache.pop(next(iter(cache)), None)
    cache[key] = result
    return result


class _Unknown(ValueError):
    """Только фиксированные коды: не отражаем содержимое файла в журнал или MCP."""


def _child(node, key: str, reason: str) -> dict:
    if not isinstance(node, dict) or not isinstance(node.get(key), dict):
        raise _Unknown(reason)
    return node[key]


def _resolve(document: dict, node: dict, section: str, refs: list, descriptions: list | None = None) -> dict:
    while "$ref" in node:
        if descriptions is not None and "description" in node:
            descriptions.append(node["description"])
        if len(node) != 1 and (document["openapi"].startswith("3.0.") or node.keys() - _ANNOTATIONS - {"$ref"}):
            raise _Unknown("reference_siblings")
        if section == "pathItems" and document["openapi"].startswith("3.0."):
            raise _Unknown("unsupported_reference")
        ref = node["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#"):
            raise _Unknown("external_reference")
        if not re.fullmatch(r"#/components/" + section + r"/[A-Za-z0-9._-]+", ref):
            raise _Unknown("unsupported_reference")
        if ref in refs:
            raise _Unknown("reference_cycle")
        if len(refs) >= 64:
            raise _Unknown("reference_limit")
        refs.append(ref)
        node = document
        for token in ref[2:].split("/"):
            node = _child(node, token, "reference_missing")
    return node


def _schema(document: dict, operation: str, refs: list) -> dict:
    method, route, status, media = operation.split()
    path = _child(document.get("paths"), route, "route_missing")
    path = _resolve(document, path, "pathItems", refs)
    action = _child(path, method.lower(), "method_missing")
    if "$ref" in action:
        raise _Unknown("unsupported_reference")
    response = _child(action.get("responses"), status, "status_missing")
    response = _resolve(document, response, "responses", refs)
    body = _child(response.get("content"), media, "media_missing")
    if "$ref" in body:
        raise _Unknown("unsupported_reference")
    return _child(body, "schema", "schema_missing")


def _types(node: dict, legacy: bool) -> set[str]:
    raw = node.get("type")
    if isinstance(raw, str):
        types = {raw}
    elif (isinstance(raw, list) and raw and not legacy and all(isinstance(item, str) for item in raw)
          and len(set(raw)) == len(raw)):
        types = set(raw)
    elif "type" not in node and "enum" in node and not legacy:
        types = _SCALARS.copy()
    else:
        raise _Unknown("invalid_or_missing_type")
    if not types <= (_SCALARS | {"object"}) or legacy and "null" in types:
        raise _Unknown("unsupported_type")
    if "nullable" in node:
        if not legacy or not isinstance(node["nullable"], bool):
            raise _Unknown("invalid_nullable")
        if node["nullable"]:
            types.add("null")
    return types


class _Bounds(NamedTuple):
    minimum: Decimal | None
    maximum: Decimal | None
    exclude_min: bool
    exclude_max: bool

    def permits(self, value: Decimal) -> bool:
        if self.minimum is not None and (value < self.minimum or self.exclude_min and value == self.minimum):
            return False
        if self.maximum is not None and (value > self.maximum or self.exclude_max and value == self.maximum):
            return False
        return True

    def has_integer(self) -> bool:
        if self.minimum is None or self.maximum is None:
            return True
        low = int(self.minimum.to_integral_value(rounding=ROUND_CEILING))
        high = int(self.maximum.to_integral_value(rounding=ROUND_FLOOR))
        if self.exclude_min and low == self.minimum:
            low += 1
        if self.exclude_max and high == self.maximum:
            high -= 1
        return low <= high


def _bounds(node: dict, legacy: bool) -> _Bounds:
    def endpoint(name):
        bound = node.get(name)
        if name in node and not isinstance(bound, Decimal):
            raise _Unknown("invalid_bounds")
        key = "exclusive" + name.capitalize()
        if key not in node:
            return bound, False
        exclusive = node[key]
        if legacy:
            if bound is None or not isinstance(exclusive, bool):
                raise _Unknown("invalid_bounds")
            return bound, exclusive
        if not isinstance(exclusive, Decimal):
            raise _Unknown("invalid_bounds")
        if bound is None or (exclusive >= bound if name == "minimum" else exclusive <= bound):
            return exclusive, True
        return bound, False

    low, left = endpoint("minimum")
    high, right = endpoint("maximum")
    return _Bounds(low, high, left, right)


def _scalar(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, Decimal):
        return "integer" if value == value.to_integral_value() else "number"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    raise _Unknown("unsupported_enum")


def _enum(raw, types: set[str], bounds: _Bounds) -> set:
    if not isinstance(raw, list) or not raw or len(raw) > 4096:
        raise _Unknown("invalid_enum")
    # Тег отделяет JSON false от 0, true от 1. Числа 1.0 и 1, напротив, равны.
    values = {(_scalar(value), value) for value in raw}
    if len(values) != len(raw):
        raise _Unknown("invalid_enum")
    values = {(kind, value) for kind, value in values
              if (kind in types or kind == "integer" and "number" in types)
              and (kind not in _NUMERIC or bounds.permits(value))}
    if not values:
        raise _Unknown("empty_domain")
    return values


def _exact(value):
    if not isinstance(value, Decimal):
        return value
    if value == value.to_integral_value():
        return str(int(value))
    return format(value, "f").rstrip("0")


def _test(node: dict, assertion: str, legacy: bool, premises: list) -> tuple[str, str | None]:
    allowed = _ANNOTATIONS | {"type", "nullable", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "enum"}
    if node.keys() - allowed:
        raise _Unknown("unsupported_schema")
    types = _types(node, legacy)
    if "object" in types:
        raise _Unknown("unsupported_type")
    bounds = _bounds(node, legacy)
    premises.extend([sorted(types), [_exact(bound) for bound in bounds]])
    if "enum" in node:
        values = _enum(node["enum"], types, bounds)
        digest = _digest(sorted((kind, _exact(value)) for kind, value in values))
        premises.append(digest)
        if assertion == "enum":
            return "verified", digest
        types = {kind for kind, _ in values}
        negative = any(value < 0 for kind, value in values if kind in _NUMERIC)
        zero = ("integer", Decimal(0)) in values
    else:
        low = bounds.minimum
        # Как и в _enum, границы ограничивают только числа. У number остаётся
        # либо интервал, либо единственная точка, либо ничего.
        if "number" in types:
            if low is not None and bounds.maximum is not None and low >= bounds.maximum:
                types -= _NUMERIC
                if bounds.permits(low):
                    types.add(_scalar(low))
        elif "integer" in types and not bounds.has_integer():
            types.remove("integer")
        if not types:
            raise _Unknown("empty_domain")
        if assertion == "enum":
            return "enum_missing", None
        negative = low is None or low < -1 or low == -1 and not bounds.exclude_min
        zero = bounds.permits(Decimal(0))
    if assertion == "required":
        return "verified", None
    if assertion in ("nullable", "nonnullable"):
        if ("null" in types) != (assertion == "nullable"):
            return "nullability_mismatch", None
    elif "null" in types:
        return "nullable", None
    elif assertion in ("zero_allowed", "zero_forbidden", "number"):
        if not types <= _NUMERIC:
            return "type_not_guaranteed", None
        if assertion == "zero_allowed" and not zero:
            return "zero_excluded", None
        if assertion == "zero_forbidden" and zero:
            return "zero_possible", None
    elif assertion in ("nonnegative_integer", "positive_integer"):
        if types != {"integer"}:
            return "type_not_guaranteed", None
        if negative:
            return "negative_possible", None
        if assertion == "positive_integer" and zero:
            return "zero_possible", None
    elif types != {assertion}:
        return "type_not_guaranteed", None
    return "verified", None


def _evaluate(document: dict, spec: dict, trace: dict, refs: list, premises: list) -> tuple[str, str | None]:
    node = _schema(document, spec["operation"], refs)
    legacy = document["openapi"].startswith("3.0.")
    trace["boundary"] = "fragment"
    for index, key in enumerate(spec["property"]):
        trace["depth"] = index
        node = _resolve(document, node, "schemas", refs)
        if node.keys() - _ANNOTATIONS - {"type", "nullable", "properties", "required", "additionalProperties"}:
            raise _Unknown("unsupported_object")
        if "additionalProperties" in node and not isinstance(node["additionalProperties"], bool):
            raise _Unknown("unsupported_object")
        types = _types(node, legacy)
        premises.append(sorted(types))
        if types != {"object"}:
            return "object_not_guaranteed", None
        required = node.get("required", [])
        if (not isinstance(required, list) or not all(isinstance(k, str) for k in required)
                or len(set(required)) != len(required)):
            raise _Unknown("invalid_required")
        node = _child(node.get("properties"), key, "property_missing")
        premises.append(key in required)
        if key not in required and spec["assertion"] != "description":
            return "property_optional", None
    trace["depth"] = len(spec["property"])
    descriptions = []
    node = _resolve(document, node, "schemas", refs, descriptions)
    if spec["assertion"] == "description":
        if "description" in node:
            descriptions.append(node["description"])
        if not descriptions or not all(isinstance(text, str) for text in descriptions):
            raise _Unknown("description_missing")
        return "verified", _digest(descriptions)
    return _test(node, spec["assertion"], legacy, premises)


def measure(source: Snapshot, spec: dict) -> dict:
    fragment = _digest([spec["path"], spec["operation"], spec["property"]])
    trace = dict(algorithm=ALGORITHM, file_sha256=source.file_sha256, fragment=fragment,
                 assertion=spec["assertion"], boundary="file")
    refs = []
    premises = [fragment, spec["conditions"]]
    value = None
    try:
        if source.error:
            raise _Unknown(source.error)
        trace["boundary"] = "operation"
        premises.append(source.document["openapi"])
        reason, value = _evaluate(source.document, spec, trace, refs, premises)
        state = "measured" if reason == "verified" else "not_guaranteed"
    except _Unknown as exc:
        state, reason = "unavailable", str(exc)
    except UnicodeError:
        state, reason = "unavailable", "invalid_text"
    # Файл и путь доказательства видны проверяющему, но не подменяют саму гарантию.
    basis = [ALGORITHM, fragment, spec["conditions"], spec["assertion"], state, reason, value]
    return dict(trace, state=state, reason=reason, assumptions_sha256=_digest(premises), reference_count=len(refs),
                references_sha256=_digest(refs), observed={"sha256": _digest(basis)})
