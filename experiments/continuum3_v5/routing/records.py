"""Один проект в памяти. Сортировка и проверка состава независимо от порядка."""

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import json


def require(condition, message):
    if not condition:
        raise ValueError(message)


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def digest(value):
    return sha256(encode(value)).hexdigest()


def write(path, value):
    with path.open("xb") as stream:
        stream.write(encode(value) + b"\n")


def seal(directory, phase, names):
    hashes = {k: digest(json.loads((directory / (k + ".sha256.json")).read_bytes()))
              for k in names}
    write(directory / (phase + ".json"),
          dict(hashes=hashes, completed_utc=datetime.now(timezone.utc).isoformat()))


def verify(directory, phase, names):
    record = json.loads((directory / (phase + ".json")).read_bytes())
    for k in names:
        actual = digest(json.loads((directory / (k + ".sha256.json")).read_bytes()))
        require(record["hashes"][k] == actual, f"{phase}: изменён блок {k}")
    return record


def migrations(view):
    return [dict(op="put", id=f"o{i}", key=f"t{i}", scope=view["scope"],
                 version=view["version"], conditions=view["slice"], source="migration",
                 source_version=view["version"], payload=row)
            for i, row in enumerate(view["history"])]


def index(rows, field):
    result = {}
    for row in rows:
        key = row[field]
        require(key not in result, f"повтор {field}: {key}")
        result[key] = row
    return result


def projects(path):
    # Строки построителя перемешаны. Запоминаем только смещения.
    groups = {}
    with Path(path).open("rb") as stream:
        offset = 0
        for line in stream:
            project = json.loads(line)["project"]
            groups.setdefault(project, []).append(offset)
            offset += len(line)
        require(groups, "пустой вход")
        for project in sorted(groups):
            cases = []
            for offset in groups[project]:
                stream.seek(offset)
                cases.append(json.loads(stream.readline()))
            yield project, sorted(cases, key=lambda r: r["case"])


@contextmanager
def archive(directory, name):
    """Выход новый. Дубликаты строк меняют отпечаток, перестановка — нет."""
    hashes = {}
    with ZipFile(directory / (name + ".zip"), "x", ZIP_DEFLATED, compresslevel=2) as z:
        def append(project, rows):
            require(project not in hashes and project.isalnum(), "некорректный ID проекта")
            lines = sorted(encode(r) + b"\n" for r in rows)
            data = b"".join(lines)
            hashes[project] = sha256(data).hexdigest()
            info = ZipInfo(project + ".jsonl")
            z.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=2)
        yield append
    write(directory / (name + ".sha256.json"), hashes)


@contextmanager
def reader(directory, name):
    hashes = json.loads((directory / (name + ".sha256.json")).read_bytes())
    with ZipFile(directory / (name + ".zip")) as z:
        require(sorted(z.namelist()) == sorted(p + ".jsonl" for p in hashes),
                f"{name}: состав проектов")
        def read(project):
            lines = z.read(project + ".jsonl").splitlines(keepends=True)
            require(sha256(b"".join(sorted(lines))).hexdigest() == hashes[project],
                    f"{name}: изменён блок {project}")
            return [json.loads(line) for line in lines]
        yield hashes.keys(), read
