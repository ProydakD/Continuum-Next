"""Разрешённые оператором локальные измерения. Ни один путь не берётся из журнала."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
from collections import Counter
from hashlib import file_digest, sha256
from pathlib import Path, PureWindowsPath

from . import json_pointer, toml_key
from .freshness import UNUSABLE
from .impact import change
from .ledger import DIGEST, canonical, check_fields, require_text, unique_fields
from .privacy import contains_secret
from .receipts import COMMIT, JOBS
from .watch_file import FilesetError, measure_fileset, read_snapshot, validate_pattern

_MAX_DATA = 16 * 1024 * 1024
FRAGMENT_KINDS = frozenset({"openapi", "python_definition", "json_pointer", "toml_key"})


def _bytes(path: Path, limit: int) -> bytes:
    if not path.is_file():
        raise ValueError("expected a regular file")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("local report or manifest too large")
    return raw


def _read(path: Path, limit: int = _MAX_DATA) -> str:
    return _bytes(path, limit).decode("utf-8-sig")


def _json(path: Path, limit: int = _MAX_DATA) -> dict:
    return _object(_read(path, limit))


def _object(text: str) -> dict:
    try:
        data = json.loads(text, object_pairs_hook=unique_fields)
    except RecursionError as exc:
        raise ValueError("nested JSON too deep") from exc
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


def _path(root: Path, raw: str) -> Path:
    relative = PureWindowsPath(require_text(raw, "path", 1000))
    if (relative.drive or relative.root or not relative.parts or ".." in relative.parts or ":" in raw
            or any(p.casefold() == ".git" or p.casefold().startswith(".env") for p in relative.parts)):
        raise ValueError("watch paths must stay under the manifest directory; no .git or .env")
    target = root.joinpath(*relative.parts).resolve()
    if not target.is_relative_to(root) or any(
            p.casefold() == ".git" or p.casefold().startswith(".env") for p in target.relative_to(root).parts):
        raise ValueError("watch path escapes the allowed project files")
    return target


def _git(root: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")
    proc = subprocess.run(["git", "--literal-pathspecs", "-C", str(root), *args],
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=5, env=env, check=True)
    identity = proc.stdout.decode("ascii").strip()
    if not COMMIT.fullmatch(identity):
        raise ValueError("expected an unambiguous Git object")
    return identity


def _dependency_pins(suffix: str, text: str, packages: set[str]) -> dict:
    """Разобрать один снимок. Неоднозначность относится только к выбранному пакету."""
    versions = {}
    if suffix == ".json":
        lock = _object(text)
        # package-lock v1, v2 и v3. Не подменяем фактическую версию диапазоном из package.json.
        if "packages" in lock:
            prefix, entries = "node_modules/", lock["packages"]
        else:
            prefix, entries = "", lock["dependencies"]
        if not isinstance(entries, dict):
            raise ValueError("expected a package map")
        for package in packages:
            item = entries.get(prefix + package)
            if isinstance(item, dict):
                versions[package] = item.get("version")
    elif suffix == ".txt":
        def normalized(name):
            return re.sub("[-_.]+", "-", name).lower()

        wanted = {normalized(package) for package in packages}
        pins = {}
        for line in text.splitlines():
            name = re.match(r"\s*([\w.-]+)", line)
            if not name:
                continue
            key = normalized(name[1])
            if key not in wanted:
                continue
            pin = re.fullmatch(r"\s*==\s*([\w.+!-]+)\s*(?:#.*)?", line[name.end():])
            if not pin or pins.setdefault(key, pin[1]) != pin[1]:
                pins[key] = None
        versions = {package: pins.get(normalized(package)) for package in packages}
    else:
        for item in tomllib.loads(text)["package"]:
            name = item["name"]
            if isinstance(name, str) and name in packages:
                version = item.get("version")
                if versions.setdefault(name, version) != version:
                    versions[name] = None
    return versions


def _dependency_versions(path: Path | None, raw: bytes | None, packages: set[str], stats: dict) -> dict[str, str]:
    if path is None or raw is None:
        return {}
    stats["parses"] += 1
    try:
        pins = _dependency_pins(path.suffix.casefold(), raw.decode("utf-8-sig"), packages)
    except (ValueError, KeyError, TypeError, RecursionError):
        return {}
    result = {}
    for package, pin in pins.items():
        try:
            value = require_text(pin, "dependency version", 128)
        except ValueError:
            continue
        if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9!+._-]*", value):
            result[package] = value
    return result


def _job(path: Path, spec: dict, commit: str) -> dict:
    record = _json(path)
    if record.get("job") != spec["job"] or record.get("kind") != spec["kind"]:
        return {"state": "wrong_job"}
    if record.get("environment") != spec["conditions"]:
        return {"state": "wrong_environment"}
    if not COMMIT.fullmatch(record["commit"]):
        raise ValueError("invalid commit")
    if record["commit"] != commit:
        # Изменился целевой коммит, но этот отчёт ничего о новом запуске не сообщает.
        return {"state": "outdated", "commit": record["commit"], "expected": commit,
                "observed": {"version": commit}}
    status = record["status"]
    if status in ("unavailable", "pending", "skipped", "cancelled"):
        return {"state": status, "commit": commit}
    if status not in ("passed", "failed"):
        raise ValueError("invalid run status")
    observed = {"version": commit}
    if "artifact_sha256" in record:
        if not DIGEST.fullmatch(record["artifact_sha256"]):
            raise ValueError("invalid artifact hash")
        observed["sha256"] = record["artifact_sha256"]
    if "identity" in spec:
        suite = record.get("suite_sha256")
        if not isinstance(suite, str) or not DIGEST.fullmatch(suite):
            raise ValueError("missing suite digest")
        if spec["identity"] == "suite":
            observed["sha256"] = suite
        else:
            if record.get("artifact_kind") != "file" or "artifact_sha256" not in record:
                raise ValueError("missing separate build artifact")
            pair = ["continuum.suite-artifact/1", suite, record["artifact_sha256"]]
            observed["sha256"] = sha256(canonical(pair).encode()).hexdigest()
    return {"state": status, "commit": commit, "observed": observed,
            "guidance": "review_counterexample" if status == "failed" else "inspect_report"}


class Watch:
    """Список путей фиксируется при запуске. При каждом чтении проверяется разрешённая область."""

    def __init__(self, path: Path, *, root: Path | None = None):
        self._manifest = path.expanduser().absolute()
        manifest = self._manifest.resolve(strict=True)
        self._target = manifest
        self.root = root.resolve(strict=True) if root is not None else manifest.parent
        raw = _bytes(manifest, 65536)
        self._manifest_digest = sha256(raw).hexdigest()
        self._configure(_object(raw.decode("utf-8-sig")))

    @classmethod
    def preview(cls, root: Path, manifest: dict) -> Watch:
        """Проверить предложение оператора в памяти, не сохраняя профиль на диск."""
        try:
            if not isinstance(manifest, dict) or len(canonical(manifest).encode()) > 65536:
                raise ValueError("expected a watch manifest of at most 64 KiB")
        except (RecursionError, TypeError) as exc:
            raise ValueError("expected a JSON watch manifest") from exc
        watch = cls.__new__(cls)
        watch._manifest = None
        watch.root = root.resolve(strict=True)
        watch._configure(manifest)
        return watch

    def _configure(self, data: dict) -> None:
        check_fields(data, {"workspace", "sources"})
        self.workspace = require_text(data["workspace"], "workspace", 128)
        sources = data["sources"]
        if not isinstance(sources, list) or not 1 <= len(sources) <= 256:
            raise ValueError("watch requires 1..256 observations")
        self.sources = []
        seen = set()
        paths = set()
        documents = set()
        slots = 0
        for row in sources:
            if not isinstance(row, dict) or not isinstance(row.get("kind"), str):
                raise ValueError("watch expects source objects")
            kind = row.get("kind")
            required = {"kind", "path", "source", "conditions"}
            if kind in JOBS:
                required.add("job")
            elif kind == "dependency":
                required.add("package")
            elif kind == "openapi":
                required.update(("operation", "property", "assertion"))
            elif kind == "python_definition":
                required.add("symbol")
            elif kind == "json_pointer":
                required.add("pointer")
            elif kind == "toml_key":
                required.add("key")
            elif kind == "fileset":
                required.add("pattern")
            elif kind not in ("file", "git"):
                raise ValueError("unknown watch source kind")
            check_fields(row, required, ("commit", "identity") if kind in JOBS else ())
            spec = {k: require_text(v, k, 1000 if k == "path" else 500) for k, v in row.items()
                    if k not in ("property", "pointer", "key")}
            if kind == "json_pointer":
                spec["pointer"] = json_pointer.validate_pointer(row["pointer"])
            if "identity" in spec and spec["identity"] not in ("suite", "suite+artifact"):
                raise ValueError("watch identity must be suite or suite+artifact")
            if "commit" in spec and not COMMIT.fullmatch(spec["commit"]):
                raise ValueError("watch commit must be a full Git object id")
            if any(contains_secret(v) for v in spec.values()):
                raise ValueError("sensitive watch parameter")
            if kind == "openapi":
                from .openapi import validate_fragment

                spec["property"] = validate_fragment(spec, row["property"])
            elif kind == "toml_key":
                spec["key"] = toml_key.validate_key(row["key"])
            elif kind == "python_definition":
                from .python_definition import validate_symbol

                validate_symbol(spec["symbol"])
            elif kind == "fileset":
                validate_pattern(spec["pattern"])
            if kind in FRAGMENT_KINDS:
                documents.add(spec["path"])
            else:
                slots += 1
            if slots + len(documents) > 64:
                raise ValueError("watch requires at most 64 sources; group fragments by file")
            if spec["path"] not in paths:
                _path(self.root, spec["path"])
                paths.add(spec["path"])
            pair = spec["source"], spec["conditions"]
            if pair in seen:
                raise ValueError("ambiguous watch source and conditions")
            seen.add(pair)
            self.sources.append(spec)
        self.profile_digest = sha256(canonical([self.workspace, self.sources]).encode()).hexdigest()
        self._configured_root = self.root
        self._has_fragments = bool(documents)
        self._has_dependencies = any(spec["kind"] == "dependency" for spec in self.sources)
        self._has_filesets = any(spec["kind"] == "fileset" for spec in self.sources)
        self._cache = {}
        self._python_cache = {}
        self._json_cache = {}
        self._toml_cache = {}
        self.stats = {}

    def check_profile(self) -> None:
        """Сверить утверждённые параметры без открытия путей из новой редакции."""
        try:
            if self.root != self._configured_root:
                raise ValueError("watch root changed")
            if self._manifest is not None:
                if self._manifest.resolve(strict=True) != self._target:
                    raise ValueError("watch manifest moved")
                if sha256(_bytes(self._target, 65536)).hexdigest() != self._manifest_digest:
                    raise ValueError("watch manifest changed")
            if sha256(canonical([self.workspace, self.sources]).encode()).hexdigest() != self.profile_digest:
                raise ValueError("watch configuration changed")
        except (ValueError, TypeError, OSError, RuntimeError) as exc:
            raise ValueError("watch profile changed or unavailable; reopen explicitly") from exc

    def _documents(self, stats: dict) -> dict:
        from . import openapi, python_definition

        paths = {}
        grouped = {}
        for index, spec in enumerate(self.sources):
            if spec["kind"] not in FRAGMENT_KINDS and spec["kind"] not in ("dependency", "file"):
                continue
            if spec["kind"] in FRAGMENT_KINDS:
                stats["fragments"] += 1
            name = spec["path"]
            if name not in paths:
                try:
                    paths[name] = _path(self.root, name)
                except (OSError, ValueError, RuntimeError):
                    paths[name] = None
            grouped.setdefault(paths[name], {}).setdefault(spec["kind"], []).append(index)
        measurements = {}
        limits = {"openapi": openapi.MAX_BYTES, "python_definition": python_definition.MAX_BYTES,
                  "json_pointer": json_pointer.MAX_BYTES, "toml_key": toml_key.MAX_BYTES, "dependency": _MAX_DATA}
        for path, groups in grouped.items():
            # Разрешаем путь файла вместе с его фрагментами до чтения.
            # Между разбором и выдачей каталог может сменить назначение.
            files = groups.pop("file", ())
            if not groups:
                continue
            limit = max(limits[kind] for kind in groups)
            source = read_snapshot(path, limit, stats)
            if source.error != "file_too_large":
                for index in files:
                    measurements[index] = (dict(state="measured", observed={"sha256": source.sha256})
                                           if source.sha256 else dict(state="unavailable"))
            if "dependency" in groups:
                indices = groups["dependency"]
                packages = {self.sources[i]["package"] for i in indices}
                versions = _dependency_versions(path, source.raw, packages, stats)
                for index in indices:
                    package = self.sources[index]["package"]
                    if package in versions:
                        measurements[index] = dict(state="measured", observed={"version": versions[package]},
                                                   package=package)
                    else:
                        measurements[index] = {"state": "unavailable"}
            if "openapi" in groups:
                document = openapi.snapshot(path, self._cache, stats, source=source)
                for index in groups["openapi"]:
                    measurements[index] = openapi.measure(document, self.sources[index])
            for kind, field, reader, cache in (
                ("python_definition", "symbol", python_definition, self._python_cache),
                ("json_pointer", "pointer", json_pointer, self._json_cache),
                ("toml_key", "key", toml_key, self._toml_cache),
            ):
                if kind not in groups:
                    continue
                selectors = (self.sources[i][field] for i in groups[kind])
                if kind == "toml_key":
                    selectors = map(tuple, selectors)
                snapshot = reader.snapshot(source, frozenset(selectors), cache, stats)
                for index in groups[kind]:
                    measurements[index] = reader.measure(snapshot, self.sources[index])
                    measurements[index]["file_sha256"] = source.sha256
        return measurements

    def observe(self) -> list:
        if self._has_fragments or self._has_filesets or self._manifest is None:
            self.check_profile()
        stats = {"physical_reads": 0, "parses": 0, "cache_hits": 0, "fragments": 0}
        measurements = self._documents(stats) if self._has_fragments or self._has_dependencies else {}
        signals = []
        head = None
        for index, spec in enumerate(self.sources):
            kind = spec["kind"]
            row = {k: spec[k] for k in ("kind", "source", "conditions")}
            if index in measurements:
                signals.append({**row, **measurements[index]})
                continue
            if "job" in spec:
                row["job"] = spec["job"]
                if "identity" in spec:
                    row["identity"] = spec["identity"]
            try:
                path = _path(self.root, spec["path"])
                if head is None and (kind == "git" or (kind in JOBS and "commit" not in spec)):
                    head = _git(self.root, "rev-parse", "--verify", "HEAD")
                if kind == "file":
                    if not path.is_file() or path.stat().st_size > 256 * 1024 * 1024:
                        raise ValueError("not a supported local file")
                    with path.open("rb") as stream:
                        digest = file_digest(stream, "sha256").hexdigest()
                    row.update(state="measured", observed={"sha256": digest})
                elif kind == "fileset":
                    if path != self.root.joinpath(*PureWindowsPath(spec["path"]).parts):
                        raise FilesetError("directory_redirected")
                    row.update(measure_fileset(path, spec, stats))
                elif kind == "git":
                    # Не блокируем контракт при коммите с правкой соседнего файла.
                    rel = path.relative_to(self.root).as_posix()
                    blob = _git(self.root, "ls-tree", "--format=%(objectname)", head, "--", rel)
                    row.update(state="measured", observed={"version": blob}, commit=head)
                else:
                    # Идентичность целевой сборки известна независимо от доступности
                    # отчёта. Отсутствие результата для B не делает запуск на A актуальным.
                    commit = spec.get("commit", head)
                    row.update(expected=commit, observed={"version": commit})
                    row.update(_job(path, spec, commit))
            except FilesetError as exc:
                row.update(state="unavailable", reason=str(exc))
            except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError):
                # Не раскрываем локальные пути, вывод Git или фрагменты отчётов клиентам MCP.
                row.update(state="unavailable")
            signals.append(row)
        self.stats = stats
        return signals


def changes(signals: list[dict]) -> list[dict]:
    result = []
    for signal in signals:
        if not signal.get("observed"):
            continue
        reason = signal.get("reason", signal["state"])
        item = change(signal["source"], conditions=signal["conditions"], **signal["observed"],
                      reason=f"watch: {signal['kind']} ({reason})")
        if signal["state"] not in ("measured", "passed"):
            item["target_only"] = True
        result.append(item)
    return result


def restrict(packet: dict, signals: list[dict]) -> None:
    """Пометить временно недоступные основания в срезе, не меняя вывод или журнал.

    Одного совпадения версии недостаточно: повтор CI на том же коммите мог
    завершиться иначе. Отрицательный сигнал всё ещё не является опровержением.
    """
    if not signals:
        return
    monitored = {(s["source"], s["conditions"]): s for s in signals}
    sources = {s["source"] for s in signals}

    def issue(row: dict) -> str | None:
        if row["source"] not in sources:
            return None
        verification = row.get("verification", {})
        conditions = row.get("conditions") or verification.get("conditions")
        if not conditions:
            return "unbound_conditions"
        signal = monitored.get((row["source"], conditions))
        if not signal:
            return None
        if signal["state"] not in ("passed", "measured"):
            return signal["state"]
        if "job" in signal and "sha256" in row and "sha256" not in signal["observed"]:
            return "missing_artifact"
        if any(row.get(k, verification.get(k)) != v for k, v in signal["observed"].items()):
            return "unconfirmed_identity"
        return None

    available, blocked, causes = set(), set(), {}
    for row in packet["evidence"]:
        if row["withdrawal"] or row.get("applicability") in UNUSABLE:
            continue
        if reason := issue(row):
            row["watch_issue"] = causes[row["id"]] = reason
        elif row["stance"] == "supports":
            available.add(row["claim"])
    for claim in packet["claims"]:
        if claim["state"] == "supported" and (claim["id"] not in available or blocked.intersection(claim["requires"])):
            claim["watch_blocked"] = True
            blocked.add(claim["id"])
    for attempt in packet["attempts"]:
        reason = causes.get(attempt["evidence_id"]) if "evidence_id" in attempt else issue(attempt)
        if reason or blocked.intersection(attempt["hypotheses"]):
            attempt["watch_issue"] = reason or "prerequisite"


def summary(signals: list[dict], report: dict) -> dict:
    counts = Counter(s["state"] for s in signals)
    count = len(report.get("restorations", []))
    return {"states": dict(counts), "affected_tasks": report["affected_tasks"], "digest": report["digest"],
            "restorations": count, "pending": bool((report["affected_tasks"] or count) and report["status"] == "preview")}
