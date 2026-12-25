"""Каноническая запись, хеширование и однонаправленная цепочка испытаний."""
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile


def wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return sha256(wire(value)).hexdigest()


def file_hash(path):
    h = sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def require(test, why):
    if not test:
        raise ValueError(why)


def read(path):
    return json.loads(Path(path).read_bytes())


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as file:
        file.write(wire(value) + b"\n")


def replace(path, value):
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(wire(value) + b"\n")
    os.replace(file.name, path)


class Evidence:
    def __init__(self, path, direction, project, branch, task):
        self.identity = dict(series="continuum.transfer/4:" + direction, project=project, branch=branch, task=task)
        self.path = path
        self.step = 0
        self.anchor = "0" * 64
        self.input_hash = None

    def emit(self, event, value):
        if event == "input":
            self.input_hash = digest(value)
        require(self.input_hash, "missing presentation")
        self.step += 1
        row = dict(self.identity, step=self.step, event=event, input_hash=self.input_hash,
                   payload=value, previous=self.anchor)
        self.anchor = digest(row)
        with self.path.open("xb" if self.step == 1 else "ab") as file:
            file.write(wire(dict(row, anchor=self.anchor)) + b"\n")
        return self.anchor


def audit_chain(path):
    anchor, count, input_hash = "0" * 64, 0, None
    ids, values = None, []
    with Path(path).open("rb") as stream:
        for line in stream:
            row = json.loads(line)
            require(line == wire(row) + b"\n", "noncanonical evidence")
            current = tuple(row[k] for k in ("series","project","branch","task"))
            if ids is None:
                ids = current
            count += 1
            if row["event"] == "input":
                input_hash = digest(row["payload"])
            require(current == ids and row["step"] == count and row["previous"] == anchor
                    and input_hash and row["input_hash"] == input_hash, "wrong assignment or input")
            anchor = row.pop("anchor")
            require(digest(row) == anchor, "damaged event")
            values.append(row)
    require(count, "empty chain")
    return values
