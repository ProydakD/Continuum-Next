"""Нет затрат на модели: канонические записи и контрольные суммы."""
import hashlib
import json
import os
from pathlib import Path
import time
from uuid import uuid4

EMPTY = b'empty-v1'
POINTS = (10, 25, 50, 100, 200)
BASELINE = '61f13c2b3430949ed0e5b94a2bad0f78268cba32'
SEED = 274200


def ms():
    return time.time_ns() // 1_000_000


def norm(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':'))


def data(obj):
    return norm(obj).encode('utf-8')


def emit(rows):
    return b''.join(data(row)+b'\n' for row in rows)


def sha(body):
    return hashlib.sha256(body).hexdigest()


def digest(obj):
    return sha(data(obj))


def filehash(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def check(ok, label):
    if not ok:
        raise ValueError(label)


def load(path):
    return json.loads(Path(path).read_bytes())


def rows(path):
    return [json.loads(line) for line in Path(path).read_bytes().splitlines()]


def durable(path, body, *, replace=False):
    """Фиксация без замены готовых квитанций."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_name('.'+uuid4().hex)
    try:
        with scratch.open('xb') as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        if replace:
            os.replace(scratch, path)
        elif os.name == 'nt':
            os.rename(scratch, path)
        else:
            os.link(scratch, path)
    finally:
        scratch.unlink(missing_ok=True)


def save(path, obj, *, replace=False):
    durable(path, data(obj)+b'\n', replace=replace)


def inventory(root):
    root = Path(root)
    check(root.is_dir() and not root.is_symlink() and not root.is_junction(), 'invalid tree')
    out = {}
    for p in sorted(root.rglob('*')):
        check(not p.is_symlink() and not p.is_junction(), 'link in inventory')
        if not p.is_dir():
            check(p.is_file(), 'special file')
            out[p.relative_to(root).as_posix()] = filehash(p)
    return out


def physical(path):
    """Включить также пустые каталоги и все журналы сервера."""
    check(path.is_dir() and not path.is_symlink() and not path.is_junction(), 'unsafe profile')
    tree=[]
    for p in sorted(path.rglob('*'),key=lambda f:f.relative_to(path).as_posix()):
        check(not p.is_symlink() and not p.is_junction(),'link in profile')
        name=p.relative_to(path).as_posix()
        if p.is_dir():
            tree.append([name,'dir'])
        else:
            check(p.is_file() and p.stat().st_nlink==1,'profile file is not independent')
            tree.append([name,p.stat().st_size,filehash(p)])
    return data(tree) if tree else EMPTY


def nbytes(snapshot):
    return 0 if snapshot==EMPTY else sum(r[1] for r in json.loads(snapshot) if len(r)==3)
