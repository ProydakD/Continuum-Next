"""Чтение только опубликованных входов и опциональных синтетических миров."""

import gzip
import json
import lzma
from hashlib import file_digest, sha256

SEAL = "61918e65515fb0605ac6290a92cbea5e776bb95f690af299357c6fe773ca2ebf"
PUBLIC_FIELDS = "aa6f1f1aad35e66e378cf9c84e47193a769d89d857887be6fcf0440bd70ce26d"


def require(condition, *where):
    if not condition:
        raise ValueError(" / ".join(map(str, where)))


def same(left, right, *where):
    if left != right:
        raise ValueError(f"{' / '.join(map(str, where))}: {str(left)[:200]} != {str(right)[:200]}")


def canon(value, ascii=False):
    return json.dumps(value, ensure_ascii=ascii, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value, ascii=False):
    return sha256(canon(value, ascii)).hexdigest()


def file_sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def rows(path):
    opener = {".xz": lzma.open, ".gz": gzip.open}.get(path.suffix, open)
    with opener(path, "rb") as stream:
        yield from map(json.loads, stream)


def keyed(records, *keys):
    index = {}
    for item in records:
        key = item[keys[0]] if len(keys) == 1 else tuple(item[k] for k in keys)
        require(key not in index, "duplicate", key)
        index[key] = item
    return index


def keys(index, expected, *where):
    missing = set(expected) - index.keys()
    unexpected = index.keys() - set(expected)
    if missing or unexpected:
        raise ValueError(f"{where}: missing={min(missing, default=None)} extra={min(unexpected, default=None)}")


def save(path, obj):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(obj, out, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        out.write("\n")


def verify_seal(data):
    path = data / "assignments/locks/outcome-packet.json"
    same(file_sha(path), SEAL, "outcome packet")
    packet = read(path)
    same(packet["protocol"], "continuum.transfer/5", path)
    supplied = data / "prereg.json"
    marker = data / "prereg.projection.json"
    if marker.is_file():
        projection = read(marker)
        same(projection["redacted"], ["/api/owner_hold"], "redacted fields")
        same(projection["source_sha256"], packet["prereg"], "prereg source")
        same(projection["published_sha256"], file_sha(supplied), "prereg publication")
        fields = read(supplied)
        fields["api"].pop("owner_hold", None)
        same(digest(fields), PUBLIC_FIELDS, "unredacted prereg fields")
    else:
        same(packet["prereg"], file_sha(supplied), "prereg")
    same(packet["manifest"], file_sha(data / "clarifications.json"), "clarifications")
    return packet


def verify_files(data, packet):
    for name, expected in packet["published"].items():
        same(file_sha(data / name), expected, name)
    return len(packet["published"])
