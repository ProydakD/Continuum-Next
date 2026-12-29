"""Адаптер stdio для установленного Continuum Next; из проекта продукт не импортируется."""
from __future__ import annotations

import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

_PROJECT = "continuum_project"
_RECALL = "continuum_recall"
_CONTEXT = "continuum_context"
_REMEMBER = "continuum_remember"
_TASK = "continuum_task"
_OPERATIONS = (
    "continuum_create_task", "continuum_claim_task", "continuum_renew_lease",
    "continuum_checkpoint_task", "continuum_finish_task", "continuum_reopen_task",
    "continuum_verify_source",
)
_FIELDS = {
    _PROJECT: (),
    _RECALL: ("query", "conditions", "version", "require_match", "limit", "strict", "require_origin"),
    _CONTEXT: ("query", "task_id", "conditions", "version", "for_use", "limit", "page", "strict",
               "require_match", "require_origin", "semantic", "max_bytes"),
    _REMEMBER: ("title", "text", "observation", "source", "conditions", "version", "sha256", "project_version"),
}
_DESCRIPTIONS = {
    _PROJECT: "Проверить привязку проекта перед работой с памятью.",
    _RECALL: "Поиск с текущей версией проекта и точными условиями. Ориентируйся на action каждого вывода.",
    _CONTEXT: "Уточнить по query или task_id; for_use=true. Начни с page=first для постраничного поиска.",
    _REMEMBER: "Только title и text — предположение. Для наблюдения добавь observation, source, conditions, "
               "version источника или sha256 и project_version проекта.",
    _TASK: "Штатная операция с задачей. Без arguments — её схема; с arguments — вызов. "
           "При записи выдаются служебные поля задачи без свободного текста.",
}
_HINT = (
    "Сначала continuum_project, затем continuum_recall(require_match=true); при необходимости "
    "continuum_context(for_use=true). Для чтения version — SHA-256 исходного состояния проекта, "
    "conditions — точные условия. Только use после сверки файлов; recheck — проверь заново, "
    "exclude — не применяй. Автонаблюдения за файлами нет. Для заметки — continuum_remember. "
    "Для связанных выводов — continuum_task: create или reopen завершённой задачи, claim, "
    "checkpoint (для отзыва — запись withdraw); передавай последнюю revision как expected_revision."
)


def _environment(root: Path) -> dict:
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "COMSPEC") if k in os.environ}
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_DATA_HOME", "XDG_CACHE_HOME",
                "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "TMP", "TEMP", "TMPDIR"):
        env[key] = str(root)
    return env


def _spec(name: str, props: dict, required: list) -> dict:
    schema = {"type": "object", "properties": props, "required": required, "additionalProperties": False}
    return {"type": "function", "name": name, "description": _DESCRIPTIONS[name], "inputSchema": schema}


def _direct_tool(name: str, schema: dict) -> dict:
    # Необязательные скаляры передаются значением либо опускаются. Ограничения берём из tools/list.
    props = {}
    for key in _FIELDS[name]:
        spec = schema["properties"][key]
        if "anyOf" in spec:
            spec = spec["anyOf"][0]
        props[key] = {k: v for k, v in spec.items() if k not in ("title", "default")}
    required = list(schema.get("required", []))
    if name in (_RECALL, _CONTEXT):
        flag = "require_match" if name == _RECALL else "for_use"
        props[flag]["enum"] = [True]
        required.extend(["version", "conditions", flag])
    return _spec(name, props, required)


def _profile_db(profile: Path) -> Path | None:
    """Отказываемся от чужой привязки вместо молчаливого создания другой БД."""
    projects = profile / "continuum" / "projects"
    if profile.resolve() != profile:
        raise RuntimeError("expected an isolated profile")
    if not profile.exists():
        return None
    database = None
    for item in profile.rglob("*"):
        if item.resolve() != item:
            raise RuntimeError("unexpected link in profile")
        if item.is_dir() and item in (projects, projects.parent):
            continue
        if not (item.parent == projects and item.is_file() and item.stat().st_nlink == 1
                and re.fullmatch(r"[a-f0-9]{64}\.sqlite3(?:-wal|-shm|-journal)?", item.name)):
            raise RuntimeError("unexpected contents in profile")
        primary = projects / item.name.split("-")[0]
        if database is not None and database != primary:
            raise RuntimeError("mixed project identities")
        database = primary
    if database is not None and (not database.is_file() or not database.stat().st_size):
        raise RuntimeError("missing or empty project database")
    return database


def _tool_error(result: dict) -> dict:
    # Не возвращаем диагностические строки MCP: они могут содержать введённый текст и локальные пути.
    message = result["content"][0]["text"].partition(": ")[2]
    if message.startswith("Conflict:"):
        return {"error": "конфликт записи; сверь состояние задачи и ревизию"}
    # Не ищем слова об ошибке БД внутри отражённых значений входных параметров Pydantic.
    if message.startswith(("Local database error", "Local file unavailable", "StorageBusy:", "event ",
                           "project database", "project identity", "project memory", "workspace differs",
                           "not a Continuum Next database", "could not enable SQLite", "SQLite quick_check",
                           "cannot map ", "recorded origin ", "origin does not refer")):
        raise RuntimeError("Continuum storage or binding failure")
    return {"error": "проверь аргументы и допустимость операции для текущего состояния"}


class Memory:
    hint = _HINT

    def __init__(self, arm: str, *, directory: Path, profile: Path, version: str, python: Path,
                 weights: Path, template: Path):
        if arm not in ("D", "D0", "D10") or not re.fullmatch("[a-f0-9]{64}", version):
            raise ValueError("invalid arm or project version")
        if not (python.is_absolute() and directory.is_absolute() and profile.is_absolute()
                and directory.is_dir() and directory.resolve() == directory
                and not (profile.is_relative_to(directory) or directory.is_relative_to(profile))):
            raise ValueError("expected separate absolute source and profile paths")
        self.directory, self.profile = directory, profile
        self.version, self.python = version, python
        self._empty_only = arm == "D0"
        self._seq = 0

    def __enter__(self):
        if self._seq:
            raise RuntimeError("session already used")
        database = _profile_db(self.profile)
        if self._empty_only and database is not None:
            raise RuntimeError("expected an empty profile")
        self.profile.mkdir(parents=True, exist_ok=True)
        self._temp = TemporaryDirectory(dir=self.profile.parent)
        self._io = ThreadPoolExecutor(max_workers=1)
        self._proc = None
        try:
            self._proc = subprocess.Popen(
                [str(self.python), "-I", "-B", "-m", "continuum_next", "--auto", "--home",
                 str(self.profile / "continuum"), "serve"],
                cwd=self.directory, env=_environment(Path(self._temp.name)),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self._connect(database)
            return self
        except BaseException:
            self._close(abort=True)
            raise

    def _connect(self, database: Path | None):
        protocol = "2025-06-18"
        hello = self._rpc("initialize", {"protocolVersion": protocol, "capabilities": {},
                                         "clientInfo": {"name": "local-bridge", "version": "1"}})
        if hello.get("protocolVersion") != protocol or hello.get("serverInfo") != {
            "name": "Continuum Next", "version": "2.7.4"
        }:
            raise RuntimeError("unexpected MCP server or protocol")
        self._rpc("notifications/initialized", {}, notify=True)
        listed = self._rpc("tools/list", {})
        self._schemas = {t["name"]: t["inputSchema"] for t in listed["tools"]}
        if not set(_FIELDS).union(_OPERATIONS) <= self._schemas.keys():
            raise RuntimeError("required MCP operation missing")
        self.tools = [_direct_tool(name, self._schemas[name]) for name in _FIELDS]
        self.tools.append(_spec(_TASK, {"operation": {"type": "string", "enum": list(_OPERATIONS)},
                                        "arguments": {"type": "object"}}, ["operation"]))
        self._identity = None
        project = self._invoke(_PROJECT, {})
        if ("error" in project or project["initialized"] != (database is not None)
                or (database is not None and database.stem != project["project_id"])):
            raise RuntimeError("profile does not belong to this checkout")
        self._identity = project["project_id"], project["checkout_id"]

    def _exchange(self, request: dict):
        self._proc.stdin.write(json.dumps(request, allow_nan=False).encode("ascii") + b"\n")
        self._proc.stdin.flush()
        if "id" not in request:
            return
        response = json.loads(self._proc.stdout.readline())
        if (response.get("jsonrpc") != "2.0" or response.get("id") != request["id"]
                or not isinstance(response.get("result"), dict)):
            raise RuntimeError("unexpected MCP response")
        return response["result"]

    def _rpc(self, method: str, params: dict, *, notify=False):
        request = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            self._seq += 1
            request["id"] = self._seq
        try:
            return self._io.submit(self._exchange, request).result(timeout=90)
        except Exception as exc:
            self._proc.kill()
            raise RuntimeError("MCP transport failed") from exc

    def _invoke(self, name: str, arguments: dict):
        result = self._rpc("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            if name == _PROJECT:
                raise RuntimeError("project binding unavailable")
            return _tool_error(result)
        output = result["structuredContent"]
        if name in (_PROJECT, _RECALL):
            project = output if name == _PROJECT else output["project"]
            if (project.pop("root_name") != self.directory.name[:250] or project["kind"] != "folder"
                    or project["project_id"] != project["local_id"] or project["watch"] or project["archive_wings"]
                    or (self._identity and (project["project_id"], project["checkout_id"]) != self._identity)):
                raise RuntimeError("unexpected checkout or profiling configuration")
        if name in (_RECALL, _CONTEXT):
            context = output["current"] if name == _RECALL else output
            if (not context.get("for_use") or context["version"] != self.version
                    or context["conditions"] != arguments["conditions"].strip() or output.get("history")):
                raise RuntimeError("unexpected memory scope")
            for match in context["matches"]:
                for claim in match["claims"]:
                    if claim["action"] not in ("use", "recheck", "exclude") or (
                        claim["action"] != "use" and ("text" in claim or any("text" in e for e in claim["evidence"]))
                    ):
                        raise RuntimeError("unexpected claim disclosure")
        if name in _OPERATIONS:
            # Ответы записи могут включать старые произвольные поля даже у отозванной задачи.
            task = output["task"]
            output["task"] = {k: task[k] for k in ("id", "status", "revision", "version", "lease_until") if k in task}
        return output

    def call(self, name: str, arguments: dict):
        if not isinstance(arguments, dict) or not isinstance(name, str):
            return {"error": "ожидаются имя инструмента и объект аргументов"}
        if name == _TASK:
            name = arguments.get("operation")
            if name not in _OPERATIONS or arguments.keys() - {"operation", "arguments"}:
                return {"error": "неизвестная операция или аргумент"}
            if "arguments" not in arguments:
                return {"name": name, "inputSchema": deepcopy(self._schemas[name])}
            arguments = arguments["arguments"]
            if not isinstance(arguments, dict) or arguments.keys() - self._schemas[name]["properties"].keys():
                return {"error": "проверь схему операции"}
        elif name not in _FIELDS or arguments.keys() - set(_FIELDS[name]):
            return {"error": "неизвестный инструмент или аргумент"}
        if name in (_RECALL, _CONTEXT):
            flag = "require_match" if name == _RECALL else "for_use"
            if (arguments.get("version") != self.version or arguments.get(flag) is not True
                    or not isinstance(arguments.get("conditions"), str) or not arguments["conditions"].strip()):
                return {"error": f"нужны текущая версия проекта, условия и {flag}=true"}
            if name == _CONTEXT and "semantic" in arguments and type(arguments["semantic"]) is not bool:
                return {"error": "ожидается логическое значение semantic"}
        if name == _REMEMBER and arguments.keys() - {"title", "text"}:
            if (arguments.get("project_version") != self.version or not arguments.get("observation")
                    or not arguments.get("source") or not arguments.get("conditions")
                    or not (arguments.get("version") or arguments.get("sha256"))):
                return {"error": "передай только title и text либо полное наблюдение с текущей project_version"}
        return self._invoke(name, arguments)

    def _close(self, *, abort: bool):
        proc = self._proc
        try:
            if proc is not None:
                if abort:
                    proc.kill()
                else:
                    proc.stdin.close()
                if proc.wait(timeout=15) != 0 and not abort:
                    raise RuntimeError("MCP server exited abnormally")
        finally:
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait()
            self._io.shutdown()
            if proc is not None:
                proc.stdin.close()
                proc.stdout.close()
            self._temp.cleanup()

    def __exit__(self, exc_type, exc, tb):
        self._close(abort=exc_type is not None)
