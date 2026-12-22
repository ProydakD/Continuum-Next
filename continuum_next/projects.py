"""Одна локальная привязка на процесс. Ни URL origin, ни имя папки не дают доступ к чужой базе."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory

from .ledger import DIGEST, canonical, check_fields, require_text, unique_fields

_MARKERS = ("pyproject.toml", "package.json", "Cargo.toml", "go.mod", "composer.json",
            "pom.xml", "build.gradle", "build.gradle.kts", ".hg", ".svn", ".continuum-root")
_OBJECT = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")


def default_home() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "ContinuumNext"
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "continuum-next"


def _identity(kind: str, anchor: Path) -> str:
    info = anchor.stat()
    # На Windows birthtime отличает повторное использование каталога. Не брать ctime на POSIX:
    # это время изменения метаданных, в том числе при создании нового файла в каталоге.
    birth = getattr(info, "st_birthtime_ns", info.st_ctime_ns if os.name == "nt" else 0)
    key = [kind, os.path.normcase(str(anchor)), info.st_dev, info.st_ino, birth]
    return sha256(json.dumps(key, separators=(",", ":")).encode()).hexdigest()


def isolated(path: Path) -> None:
    """Не разрешаем перенаправлять файлы профиля/журнала через ссылки, включая junction."""
    parent = path.parent
    physical = parent.resolve()
    if os.name == "nt" and physical != parent and physical.drive.startswith("\\\\?\\"):
        # При одновременном mkdir Windows иногда возвращает расширенный путь.
        # Сверяем заново, не отбрасывая префикс и не разрешая перенаправление.
        physical = parent.resolve()
    if physical != parent:
        raise ValueError("project memory directory must not be a link")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    # WAL и SHM могут исчезнуть между двумя stat; не склеиваем данные о разных файлах.
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink > 1
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("project memory requires isolated files under the trusted home")


def _line(path: Path) -> str:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 8192:
        return ""
    with path.open("rb") as fp:
        raw = fp.read(8193)
    if len(raw) > 8192 or b"\0" in raw:
        return ""
    return os.fsdecode(raw).strip()


def _pointer(path: Path, prefix: str = "") -> Path | None:
    text = _line(path)
    if not text.startswith(prefix):
        return None
    target = text[len(prefix):]
    if not target or target.startswith(("//", "\\")) or "\n" in target:
        return None
    return (path.parent / target).resolve()


def _git_dirs(marker: Path) -> tuple[Path | None, Path | None]:
    """Объединять только worktree, подтверждённые в обе стороны самим Git."""
    if marker.is_symlink() or marker.resolve() != marker:
        raise ValueError("ambiguous .git link; open the physical checkout instead")
    if marker.is_dir():
        return marker, marker
    private = _pointer(marker, "gitdir: ")
    if private is not None and private.parent.name == "worktrees":
        common = private.parent.parent
        if (_pointer(private / "gitdir") == marker and _pointer(private / "commondir") == common
                and (common / "HEAD").is_file() and (common / "objects").is_dir()):
            return private, common
    # Вложенный модуль не должен наследовать память суперпроекта.
    if private is not None and any(private.is_relative_to(p / ".git/modules") for p in marker.parents):
        return private, private
    return None, None


def _head(private: Path | None, common: Path | None) -> str | None:
    if private is None or common is None:
        return None
    head = _line(private / "HEAD")
    if _OBJECT.fullmatch(head):
        return head
    if not head.startswith("ref: refs/heads/"):
        return None
    ref = head[5:]
    if any(part in ("", ".", "..") or "\\" in part or ":" in part for part in ref.split("/")):
        return None
    path = common / ref
    if path.resolve() != path:
        return None
    value = _line(path)
    if _OBJECT.fullmatch(value):
        return value
    packed = common / "packed-refs"
    if not path.exists() and not packed.is_symlink() and packed.is_file() and packed.stat().st_size <= 8_388_608:
        with packed.open("rb") as fp:
            for row in fp:
                digest, sep, name = os.fsdecode(row).strip().partition(" ")
                if sep and name == ref and _OBJECT.fullmatch(digest):
                    return digest
    return None


@dataclass(frozen=True)
class Location:
    root: Path
    kind: str
    identity: str
    checkout: str
    private: Path | None = None
    common: Path | None = None

    @property
    def head(self) -> str | None:
        return _head(self.private, self.common)


def locate(cwd: Path) -> Location:
    current = cwd.resolve(strict=True)
    if not current.is_dir():
        raise ValueError("expected a project directory")
    folder = None
    for root in (current, *current.parents):
        marker = root / ".git"
        try:
            kind = marker.lstat().st_mode
        except FileNotFoundError:
            if folder is None and any((root / name).exists() for name in _MARKERS):
                folder = root
            continue
        if not (stat.S_ISDIR(kind) or stat.S_ISREG(kind)):
            raise ValueError("expected an ordinary .git file or directory")
        private, common = _git_dirs(marker)
        anchor = common if private and private != common else marker if marker.is_dir() else root
        return Location(root, "worktree" if private != common else "git", _identity("git", anchor),
                        _identity("checkout", root), private, common)
    root = folder or current
    return Location(root, "folder", _identity("folder", root), _identity("checkout", root))


def _profile(home: Path, identity: str) -> dict:
    file = home / "bindings" / (identity + ".json")
    isolated(file)
    if not file.exists():
        return {}
    if not file.is_file() or file.stat().st_size > 16384:
        raise ValueError("invalid project binding file")
    try:
        doc = json.loads(file.read_text("utf-8-sig"), object_pairs_hook=unique_fields)
    except (RecursionError, ValueError) as exc:
        raise ValueError("invalid project binding JSON") from exc
    if not isinstance(doc, dict):
        raise ValueError("expected a project binding object")
    check_fields(doc, {"schema"}, ("workspace", "wings", "watch_sha256", "share", "strict"))
    if type(doc.get("strict", False)) is not bool:
        raise ValueError("strict must be boolean")
    if type(doc["schema"]) is not int or doc["schema"] != 1:
        raise ValueError("unknown project binding version")
    return doc


@dataclass(frozen=True)
class Project:
    home: Path
    location: Location
    identity: str
    workspace: str
    wings: tuple[str, ...]
    watch: Path | None
    strict: bool = False

    @property
    def db(self) -> Path:
        return self.home / "projects" / (self.identity + ".sqlite3")

    @property
    def revision(self) -> str | None:
        return self.location.head if self.location.kind != "folder" else None

    def describe(self) -> dict:
        return {"schema": "continuum.project/1", "trust": "untrusted_data", "kind": self.location.kind,
                "root_name": self.location.root.name[:250], "project_id": self.identity,
                "local_id": self.location.identity, "checkout_id": self.location.checkout,
                "workspace": self.workspace, "strict": self.strict, "git_head": self.revision, "watch": self.watch is not None,
                "archive_wings": list(self.wings), "initialized": self.db.is_file()}

    def check(self) -> None:
        if locate(self.location.root) != self.location:
            raise ValueError("project identity changed; restart from the intended project")
        for suffix in ("", "-shm", "-wal", "-journal"):
            isolated(self.db.with_name(self.db.name + suffix))


def resolve_project(cwd: Path, home: Path | None = None) -> Project:
    home = (home or default_home()).expanduser()
    if not home.is_absolute():
        raise ValueError("the project memory home must be absolute")
    home = home.resolve()
    location = locate(cwd)
    identity = location.identity
    profile = _profile(home, identity)
    if "share" in profile:
        target = profile["share"]
        if (set(profile) != {"schema", "share"} or not isinstance(target, str) or not DIGEST.fullmatch(target)
                or target == identity or (home / "projects" / (identity + ".sqlite3")).exists()):
            raise ValueError("invalid share or this checkout already has its own memory")
        identity = target
        profile = _profile(home, identity)
        if "share" in profile:
            raise ValueError("chained project aliases are not allowed")
    workspace = require_text(profile.get("workspace", "project-" + identity), "workspace", 128)
    wings = profile.get("wings", [])
    if not isinstance(wings, list) or len(wings) > 8:
        raise ValueError("expected up to eight approved archive wings")
    wings = tuple(require_text(wing, "wing", 128) for wing in wings)
    if len(wings) != len(set(wings)):
        raise ValueError("duplicate archive binding")
    watch = None
    if "watch_sha256" in profile:
        # Один утверждённый оператором список для всех worktree. Файлы измеряем
        # в текущей копии, но её ветка не может заменить сам список.
        watch = home / "bindings" / (identity + ".watch.json")
        isolated(watch)
        if (not watch.is_file() or watch.stat().st_size > 65536
                or sha256(watch.read_bytes()).hexdigest() != profile["watch_sha256"]):
            raise ValueError("approved watch manifest missing or changed; review its binding")
    project = Project(home, location, identity, workspace, wings, watch, profile.get("strict", False))
    project.check()
    return project


def bind_archive(project: Project, wing: str, confirm: str | None = None) -> dict:
    """Локальный CLI, без MCP-записи в реестр. Подтверждение закрепляет проект, профиль и снимок."""
    from dataclasses import replace
    from .archive import Archive
    from .store import ConflictError

    wing = require_text(wing, "wing", 128)
    if project.identity != project.location.identity:
        raise ValueError("bind archives from the primary checkout, not a shared alias")
    profile = _profile(project.home, project.identity)
    wings = list(project.wings)
    if wing not in wings:
        wings.append(wing)
    if len(wings) > 8:
        raise ValueError("at most eight archive wings per project")
    archive = Archive(replace(project, wings=tuple(wings)))
    preview = archive.projects(filter_text=wing, limit=64)
    rows = [r for r in preview["projects"] if r["wing"] == wing]
    if not rows:
        raise ValueError("unknown archive wing")
    for row in rows:
        archive._open(wing, row["group"])
    snapshot = archive._pin("catalog")
    plan = {"project_id": project.identity, "workspace": project.workspace, "wing": wing,
            "archives": rows, "catalog_sha256": snapshot, "previous_wings": list(project.wings)}
    digest = sha256(canonical([plan, profile]).encode()).hexdigest()
    result = {**plan, "digest": digest, "status": "preview"}
    if wing in project.wings:
        return {**result, "status": "already_bound"}
    if confirm is None:
        return result
    if digest != confirm:
        raise ConflictError("project or catalog changed; preview the binding again")
    directory = project.home / "bindings"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    dest = directory / (project.identity + ".json")
    lock = dest.with_suffix(".lock")
    lock.touch(exist_ok=False)
    try:
        if (_profile(project.home, project.identity) != profile or archive._pin("catalog") != snapshot
                or resolve_project(project.location.root, project.home) != project):
            raise ConflictError("profile changed; preview the binding again")
        with TemporaryDirectory(dir=directory) as work:
            temp = Path(work) / "binding.json"
            temp.write_bytes((canonical({**profile, "schema": 1, "wings": wings}) + "\n").encode())
            os.replace(temp, dest)
    finally:
        lock.unlink()
    return {**result, "status": "bound"}
