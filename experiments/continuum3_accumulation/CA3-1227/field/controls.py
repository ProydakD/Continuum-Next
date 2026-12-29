"""Изолированные адаптеры без памяти, с Markdown и с MemPalace по stdio."""
import hashlib
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import tempfile
import threading

# Зафиксированы до первой записи. Копии, а не ссылки на пользовательский кеш.
WEIGHTS = {
    "config.json": "b567c7d5a55b636c95186aaf993f9a8920842b7e05a9e703e68b23cab2c3a670",
    "model.onnx": "4f148ba8ae9c2c7fbee4af2b132db8d06c6a6545b47fc83bbb98c3d22b8393e6",
    "special_tokens_map.json": "b6d346be366a7d1d48332dbc9fdf3bf8960b5d879522b7799ddba59e76237ee3",
    "tokenizer.json": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0",
    "tokenizer_config.json": "7702051bbc4953b94d47fa1d61b42ed4cbb3c71b501a8dd7183a823f8bea1f20",
    "vocab.txt": "07eced375cec144d27c900241f3e339478dec958f92fddbc551f295c992038a3",
}
VERSIONS = {"mempalace": "3.12.0", "chromadb": "1.5.9"}


def _spec(name, description, *fields, optional=()):
    properties = {key: {"type": "string"} for key in (*fields, *optional)}
    for key, value in (("wing", "project"), ("limit", 5), ("candidate_strategy", "union")):
        if key in properties:
            properties[key] = {"type": "integer" if key == "limit" else "string", "enum": [value]}
    return {
        "type": "function", "name": name, "description": description,
        "inputSchema": {"type": "object", "properties": properties,
                        "required": list(fields), "additionalProperties": False},
    }


def _tools(arm):
    if arm == "A":
        return "", []
    if arm == "B":
        return (
            "Открой handoff.md целиком или найди нужные разделы. Обнови указатель, "
            "пометь отозванное и исправь разделы или весь файл.",
            [
                _spec("handoff_read", "Весь Markdown или блок от названного заголовка "
                      "до следующего любого уровня. Заголовок без #.", optional=("heading",)),
                _spec("handoff_search", "Строки по подстроке без учёта регистра, с номерами "
                      "и заголовками. Без query — оглавление.", optional=("query",)),
                _spec("handoff_edit", "Замени единственное точное вхождение old на new "
                      "(пустая строка удаляет).", "old", "new"),
                _spec("handoff_section", "Замени тело блока heading (без #) на content "
                      "или добавь новый раздел ## в конце.", "heading", "content"),
                _spec("handoff_write", "Полностью замени handoff.md переданным Markdown.", "content"),
            ],
        )
    if arm == "C":
        return (
            "Начни с mempalace_search (wing=project, limit=5, candidate_strategy=union). "
            "Читай по drawer_id. Разделяй темы по комнатам, указывай ревизию и что заменено.",
            [
                _spec("mempalace_search", "Поиск по смыслу и словам в крыле project.",
                      "query", "wing", "limit", "candidate_strategy"),
                _spec("mempalace_get_drawer", "Полная запись по ID.", "drawer_id"),
                _spec("mempalace_add_drawer", "Сохрани запись. room — название темы, "
                      "source_file — относительный путь в проекте.",
                      "wing", "room", "content", "source_file"),
                _spec("mempalace_update_drawer", "Замени содержимое записи по ID.",
                      "drawer_id", "content"),
            ],
        )
    raise ValueError("Неизвестный режим")


def _valid(schema, values):
    fields = schema["properties"]
    if not isinstance(values, dict) or not set(schema["required"]) <= values.keys() <= fields.keys():
        return False
    for key, value in values.items():
        field = fields[key]
        if "enum" in field:
            if type(value) is not type(field["enum"][0]) or value not in field["enum"]:
                return False
        elif not isinstance(value, str) or "\0" in value or re.search(r"[\ud800-\udfff]", value):
            return False
    return True


def _headings(lines):
    titles = {}
    fence = None
    for number, line in enumerate(lines):
        if fence:
            if re.fullmatch(r" {0,3}" + fence + fence[0] + r"*\s*", line):
                fence = None
            continue
        opening = re.match(r" {0,3}(\x60{3,}|~{3,})", line)
        if opening:
            fence = opening[1]
            continue
        heading = re.match(r" {0,3}#{1,6}\s+(.+)", line)
        if heading:
            titles[number] = re.sub(r"\s+#+$", "", heading[1]).strip()
    return titles


def _save(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        scratch = Path(handle.name)
    try:
        scratch.write_bytes(content.encode("utf-8"))
        scratch.replace(path)
    finally:
        scratch.unlink(missing_ok=True)
    return {"saved": True, "characters": len(content)}


def _handoff(path, operation, args):
    text = path.read_bytes().decode("utf-8")
    if operation == "handoff_write":
        return _save(path, args["content"])
    if operation == "handoff_edit":
        old = args["old"]
        if not old or text.find(old) < 0 or text.find(old) != text.rfind(old):
            return {"error": "Нужно ровно одно вхождение old."}
        return _save(path, text.replace(old, args["new"], 1))
    lines = text.splitlines(keepends=True)
    headings = _headings(lines)
    if operation == "handoff_search":
        needle = args.get("query", "").casefold()
        matches = []
        current = ""
        for pos, line in enumerate(lines):
            current = headings.get(pos, current)
            matched = needle in line.casefold() if needle else pos in headings
            if matched:
                matches.append({"line": pos + 1, "heading": current, "text": line.rstrip("\r\n")})
        return matches
    if operation == "handoff_read" and "heading" not in args:
        return text
    title = args["heading"].strip()
    if not title or "\n" in title or "\r" in title or title.startswith("#"):
        return {"error": "Укажите текст заголовка одной строкой без #."}
    found = [i for i, label in headings.items() if label == title]
    if len(found) > 1:
        return {"error": "Несколько таких заголовков. Используйте чтение файла и точечную замену."}
    if not found:
        if operation == "handoff_read":
            return {"error": "Раздел не найден."}
        prefix = text.rstrip("\r\n") + "\n\n" if text else ""
        return _save(path, prefix + "## " + title + "\n" + args["content"].rstrip("\r\n") + "\n")
    start = found[0]
    end = next((i for i in headings if i > start), len(lines))
    if operation == "handoff_read":
        return "".join(lines[start:end])
    body = args["content"].rstrip("\r\n") + ("\n\n" if end < len(lines) else "\n")
    lines[start:end] = [lines[start].rstrip("\r\n") + "\n", body]
    return _save(path, "".join(lines))


def _environment(home: Path, weights: Path):
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC") if k in os.environ}
    folders = {
        "HOME": ".", "USERPROFILE": ".", "APPDATA": "roaming", "LOCALAPPDATA": "local",
        "TMPDIR": "tmp", "TEMP": "tmp", "TMP": "tmp", "MEMPALACE_CONFIG_DIR": "cfg",
        "XDG_DATA_HOME": "data", "XDG_STATE_HOME": "state", "XDG_CACHE_HOME": ".cache",
        "XDG_CONFIG_HOME": "config", "XDG_RUNTIME_DIR": "runtime",
    }
    for key, name in folders.items():
        dest = home / name
        dest.mkdir(exist_ok=True, mode=0o700)
        env[key] = str(dest)
    env.update(ANONYMIZED_TELEMETRY="False", MEMPALACE_EMBEDDING_MODEL="minilm",
               MEMPALACE_EMBEDDING_DEVICE="cpu", MEMPALACE_MCP_IDLE_HOURS="0",
               HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    model = home / ".cache/chroma/onnx_models/all-MiniLM-L6-v2/onnx"
    model.mkdir(parents=True)
    for name, digest in WEIGHTS.items():
        with (weights / "onnx" / name).open("rb") as src, (model / name).open("xb") as dst:
            shutil.copyfileobj(src, dst)
        with (model / name).open("rb") as local:
            if hashlib.file_digest(local, "sha256").hexdigest() != digest:
                raise RuntimeError("Неверная контрольная сумма MiniLM")
    return env


def _valid_hit(hit):
    if hit.get("fallback_reason") or hit["wing"] != "project" or not hit.get("drawer_id"):
        return False
    # Без max_distance Chroma не вычисляет расстояние для чисто лексического
    # кандидата за пределами исходной векторной выборки. Это не fallback.
    if hit["matched_via"] == "bm25_backend" and hit["distance"] is None:
        return hit["similarity"] is None and math.isfinite(hit["bm25_score"])
    return hit["matched_via"] in {"drawer", "drawer+closet", "bm25_backend"} and (
        isinstance(hit["distance"], (int, float)) and math.isfinite(hit["distance"])
    )


class _Palace:
    def __init__(self, directory, profile, python, env):
        self.palace = profile / "palace"
        self.db = self.palace / "chroma.sqlite3"
        self.populated = self.db.is_file()
        if not self.populated and self.palace.exists() and any(self.palace.iterdir()):
            raise RuntimeError("Неполный профиль")
        self.sequence = 0
        self.process = subprocess.Popen(
            [python, "-I", "-B", "-m", "mempalace.mcp_server",
             "--palace", self.palace, "--backend", "chroma"],
            cwd=directory, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def _abort(self):
        if self.process.poll() is not None:
            return
        if os.name == "nt":
            # Перенаправитель python.exe в venv на Windows создаёт дочерний процесс.
            subprocess.run([Path(os.environ["SYSTEMROOT"]) / "System32/taskkill.exe",
                            "/PID", str(self.process.pid), "/T", "/F"],
                           creationflags=subprocess.CREATE_NO_WINDOW,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=10)
        if self.process.poll() is None:
            self.process.kill()

    def close(self):
        try:
            self.process.stdin.close()
            try:
                code = self.process.wait(timeout=45)
            except subprocess.TimeoutExpired:
                self._abort()
                self.process.wait(timeout=15)
                raise RuntimeError("Сервер не завершил запись") from None
            if code != 0:
                raise RuntimeError("Нештатное завершение сервера")
        finally:
            self.process.stdout.close()

    def _rpc(self, method, params, *, notify=False):
        request = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            self.sequence += 1
            request["id"] = self.sequence
        timer = threading.Timer(120, self._abort)
        timer.start()
        try:
            self.process.stdin.write((json.dumps(request) + "\n").encode())
            self.process.stdin.flush()
            if notify:
                return
            line = self.process.stdout.readline()
        finally:
            timer.cancel()
            timer.join()
        if not line:
            raise RuntimeError("Нет ответа сервера")
        reply = json.loads(line)
        if (reply.get("jsonrpc") != "2.0" or reply.get("id") != self.sequence
                or "error" in reply or not isinstance(reply.get("result"), dict)):
            raise RuntimeError("Ошибка обмена MCP")
        return reply["result"]

    def _tool(self, name, args):
        result = self._rpc("tools/call", {"name": name, "arguments": args})
        if result.get("isError") or len(result.get("content", [])) != 1:
            raise RuntimeError("Ошибка вызова MCP")
        data = json.loads(result["content"][0]["text"])
        if not isinstance(data, dict):
            raise RuntimeError("Неизвестный ответ MCP")
        return data

    def start(self, tools):
        hello = self._rpc("initialize", {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "local", "version": "1"},
        })
        if hello.get("serverInfo") != {"name": "mempalace", "version": VERSIONS["mempalace"]}:
            raise RuntimeError("Неверная версия сервера")
        self._rpc("notifications/initialized", {}, notify=True)
        catalog = {t["name"]: t["inputSchema"] for t in self._rpc("tools/list", {})["tools"]}
        for spec in tools:
            wanted = spec["inputSchema"]["properties"]
            if not wanted.keys() <= catalog.get(spec["name"], {}).get("properties", {}).keys():
                raise RuntimeError("Не хватает обязательных операций")
        if "union" not in catalog["mempalace_search"]["properties"]["candidate_strategy"]["enum"]:
            raise RuntimeError("Нет объединённого поиска")
        self.check_status()

    def check_status(self):
        status = self._tool("mempalace_status", {})
        packages = status["library_versions"]
        if (status.get("backend") != "chroma" or packages["stale"]
                or any(packages["serving"].get(k) != v for k, v in VERSIONS.items())
                or status.get("vector_disabled") or status["sqlite_integrity"]["ok"] is False
                or status["updates"]["server"]["enabled"]):
            raise RuntimeError("Неверная конфигурация или повреждение хранилища")
        if self.populated:
            if "error" in status or status.get("embedding_device") != "cpu":
                raise RuntimeError("Хранилище недоступно")
            model_path = self.palace / "mempalace_embedder.json"
            model = json.loads(model_path.read_text(encoding="utf-8"))["mempalace_drawers"]
            if model["model_name"] != "minilm" or model["dimension"] not in (0, 384):
                raise RuntimeError("Иной векторный индекс")
        elif status.get("error") != "Chroma database missing":
            raise RuntimeError("Неожиданное состояние нового профиля")
        self.status = {k: status[k] for k in ("backend", "embedding_device", "total_drawers")
                       if k in status}
        self.status["versions"] = packages["serving"]

    def call(self, name, args):
        if "source_file" in args:
            source = PureWindowsPath(args["source_file"])
            if (not source.parts or source.anchor or ".." in source.parts or ":" in str(source)
                    or source.is_reserved() or any(p.endswith((" ", ".")) for p in source.parts)):
                return {"error": "Нужен относительный путь в проекте."}
        if "room" in args:
            room = args["room"]
            if ".." in room or not re.fullmatch(r"[^\W_](?:[\w .'-]{0,126}[^\W_])?", room):
                return {"error": "Название темы: буквы, цифры и внутренние пробелы или дефисы, до 128 знаков."}
        if any(not str(value).strip() for value in args.values()) or len(args.get("content", "")) > 100000:
            return {"error": "Все поля непустые, текст до 100000 знаков."}
        if "drawer_id" in args and not re.fullmatch(r"drawer_project_[\w .'-]+", args["drawer_id"]):
            return {"error": "Неизвестный ID."}
        result = self._tool(name, args)
        if any(result.get(key) for key in ("vector_disabled", "fallback", "fallback_reason",
                                            "candidate_strategy_fallback")):
            raise RuntimeError("Поиск перешёл на запасной режим")
        if "error" in result:
            message = result["error"]
            if not self.populated and not self.db.exists() and message in (
                    "No palace found", "Chroma database missing"):
                if name == "mempalace_search" and result.get("results") == []:
                    return {"results": [], "empty": True}
                if "drawer_id" in args:
                    return {"error": "Запись не найдена."}
            if message == "Drawer not found: " + args.get("drawer_id", ""):
                return {"error": "Запись не найдена."}
            raise RuntimeError("Операция хранилища не выполнена")
        if name == "mempalace_search":
            hits = result["results"]
            if (result.get("distance_metric") != "cosine" or len(hits) > 5
                    or result["filters"]["wing"] != "project"
                    or any(not _valid_hit(hit) for hit in hits)):
                raise RuntimeError("Не подтверждён режим поиска")
        elif name == "mempalace_get_drawer":
            if result.get("drawer_id") != args["drawer_id"] or "content" not in result:
                raise RuntimeError("Получена неверная запись")
            # Не передаём служебную идентичность каталога и машины.
            meta = result["metadata"]
            result["metadata"] = {k: meta[k] for k in ("source_file", "filed_at", "last_modified")
                                  if k in meta}
        else:
            if not result.get("success") or not result.get("drawer_id") or not self.db.is_file():
                raise RuntimeError("Запись не подтверждена")
            if not self.populated:
                self.populated = True
                self.check_status()
        return result


class Memory:
    def __init__(self, arm: str, *, directory: Path, profile: Path, version: str,
                 python: Path, weights: Path, template: Path):
        self.hint, self.tools = _tools(arm)
        self._schemas = {t["name"]: t["inputSchema"] for t in self.tools}
        self._arm = arm
        self._directory = directory
        self._profile = profile
        self._python = python
        self._weights = weights
        self._template = template
        self._note = profile / "handoff.md"
        self._started = self._active = False
        self._server = self._temp = None

    def __enter__(self):
        if self._started:
            raise RuntimeError("Нужна новая сессия")
        self._started = True
        if self._arm != "A":
            base, profile = self._directory.resolve(), self._profile.resolve()
            if (not self._directory.is_absolute() or not self._profile.is_absolute()
                    or base.is_relative_to(profile) or profile.is_relative_to(base)):
                raise ValueError("Нужны отдельные абсолютные пути")
            self._profile.mkdir(parents=True, exist_ok=True)
        if self._arm == "B":
            if self._note.is_symlink():
                raise RuntimeError("Недопустимый профиль")
            if not self._note.exists():
                _save(self._note, self._template.read_text(encoding="utf-8"))
        if self._arm == "C":
            self._temp = tempfile.TemporaryDirectory(dir=self._profile.parent)
            try:
                env = _environment(Path(self._temp.name), self._weights)
                self._server = _Palace(self._directory, self._profile, self._python, env)
                self._server.start(self.tools)
            except BaseException:
                self.__exit__(None, None, None)
                raise
        self._active = True
        return self

    def call(self, name, arguments):
        if not self._active:
            raise RuntimeError("Нет открытой сессии")
        if not isinstance(name, str) or name not in self._schemas:
            return {"error": "Нет такой операции."}
        if not _valid(self._schemas[name], arguments):
            return {"error": "Проверьте параметры операции."}
        if self._arm == "B":
            return _handoff(self._note, name, arguments)
        return self._server.call(name, arguments)

    def __exit__(self, exc_type, exc_value, traceback):
        self._active = False
        try:
            if self._server is not None:
                self._server.close()
        finally:
            if self._temp is not None:
                self._temp.cleanup()
