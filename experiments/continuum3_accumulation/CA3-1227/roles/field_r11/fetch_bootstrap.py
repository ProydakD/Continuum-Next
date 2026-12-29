"""Only anonymous bytes and pinned digests. Never install or execute packages here."""
import base64
import hashlib
import io
import json
from pathlib import Path
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
PRIVATE = ROOT / "private/field_r11/bootstrap"
PUBLIC = ROOT / "roles/field_r11/bootstrap.json"
VERSION = "5.7.2"
ENDPOINT = "https://registry.npmjs.org/typescript/"
TARBALL = ENDPOINT + "-/typescript-" + VERSION + ".tgz"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def read_public(url, cap):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(url, timeout=40) as response:
        assert response.geturl() == url and response.status == 200
        data = response.read(cap + 1)
        assert len(data) <= cap
        return data


def main():
    info = json.loads(read_public(ENDPOINT + VERSION, 100000))
    assert info["version"] == VERSION and info["name"] == "typescript" and info["license"] == "Apache-2.0"
    assert info["dist"]["tarball"] == TARBALL
    integrity = info["dist"]["integrity"]
    body = read_public(TARBALL, 6_000_000)
    assert integrity == "sha512-" + base64.b64encode(hashlib.sha512(body).digest()).decode()
    files = {}
    with tarfile.open(fileobj=io.BytesIO(body), mode="r:gz") as tgz:
        for path in ["package/lib/typescript.js", "package/LICENSE.txt"]:
            item = tgz.getmember(path)
            assert item.isfile() and item.size < 11_000_000
            files[Path(path).name] = tgz.extractfile(item).read()
    assert b"Apache License" in files["LICENSE.txt"]
    metadata = dict(name="typescript", version=VERSION, license=info["license"], tarball=TARBALL,
                    integrity=integrity, sha256={k: hashlib.sha256(v).hexdigest() for k, v in files.items()})
    if PUBLIC.exists():
        assert metadata == json.loads(PUBLIC.read_bytes())
    else:
        PUBLIC.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8", newline="\n")
    PRIVATE.mkdir(exist_ok=True)
    for k, content in files.items():
        dest = PRIVATE / k
        if dest.exists():
            assert dest.read_bytes() == content
        else:
            dest.write_bytes(content)
    print(metadata)


if __name__ == "__main__":
    main()
