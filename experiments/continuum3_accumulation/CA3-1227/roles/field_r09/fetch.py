"""Только анонимное чтение фиксированных архивов как байтов. Никаких установок."""
import json
from pathlib import Path
import sys
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request

sys.path.insert(0, str(Path(__file__).resolve().parent))
from field import HERE, OUT, put, save, sha

DEPS = OUT / "archives"
PYTHON = "cpython-3.12.0+20231002-x86_64-unknown-linux-gnu-install_only.tar.gz"
RELEASE = "https://github.com/astral-sh/python-build-standalone/releases/download/20231002/"
DIGEST = "e51a5293f214053ddb4645b2c9f84542e2ef86870b8655704367bd4b29d39fe9"
PINS = (
    ("numpy", "1.26.1", "numpy-1.26.1-cp312-cp312-manylinux_2_17_x86_64.manylinux2014_x86_64.whl",
        "dcfaf015b79d1f9f9c9fd0731a907407dc3e45769262d657d754c3a028586124"),
    ("python-dateutil", "2.8.2", "python_dateutil-2.8.2-py2.py3-none-any.whl",
        "961d03dc3453ebbc59dbdea9e4e11c5651520a876d0f4db161e8674aae935da9"),
    ("pytz", "2023.3.post1", "pytz-2023.3.post1-py2.py3-none-any.whl",
        "ce42d816b81b68506614c11e8937d3aa9e41007ceb50bfdcb0749b921bf646c7"),
    ("tzdata", "2023.3", "tzdata-2023.3-py2.py3-none-any.whl",
        "7e65763eef3120314099b6939b5546db7adce1e7d6f2e179e3df563c70511eda"),
    ("six", "1.16.0", "six-1.16.0-py2.py3-none-any.whl",
        "8abb2f1d86890a2dfb989f9a77cfcfd3e47c2a354b01111771326f8aa26e0254"),
)


def checked(url):
    parsed = urlparse(url)
    assert parsed.scheme == "https" and parsed.port in (None, 443) and not parsed.username and not parsed.password
    assert parsed.hostname in ("pypi.org", "files.pythonhosted.org", "github.com",
                               "objects.githubusercontent.com", "release-assets.githubusercontent.com")


class PublicRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        checked(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def get(url, limit):
    checked(url)
    request = Request(url, headers={"User-Agent": "public-r09-dependency-replay/1.0"})
    try:
        with build_opener(ProxyHandler({}), PublicRedirect()).open(request, timeout=100) as response:
            assert response.status == 200
            body = response.read(limit + 1)
    except URLError as exc:
        raise RuntimeError(f"public download failed: {getattr(exc, 'code', 'transport')}") from None
    assert 0 < len(body) <= limit
    return body


def archive(name, url, digest):
    dest = DEPS / name
    body = dest.read_bytes() if dest.exists() else get(url, 100_000_000)
    assert digest == sha(body)
    put(dest, body)
    print(name.split("-")[0], len(body), flush=True)
    return dict(name=name, bytes=len(body), sha256=digest, url=url)


def main():
    sums = get(RELEASE + "SHA256SUMS", 3_000_000)
    assert (DIGEST + "  " + PYTHON).encode() in sums.splitlines()
    files = [archive(PYTHON, RELEASE + PYTHON, DIGEST)]
    for package, version, name, digest in PINS:
        origin = f"https://pypi.org/pypi/{package}/{version}/json"
        metadata = json.loads(get(origin, 3_000_000))
        (item,) = (r for r in metadata["urls"] if r["filename"] == name)
        assert not item["yanked"] and item["digests"]["sha256"] == digest
        assert item["upload_time_iso_8601"] < "2023-11-01"
        assert item["url"].startswith("https://files.pythonhosted.org/") and item["url"].endswith("/" + name)
        row = archive(name, item["url"], digest)
        assert item["size"] == row["bytes"]
        files.append(dict(**row, origin=origin, uploaded=item["upload_time_iso_8601"]))
    save(HERE / "dependencies.json", files)


if __name__ == "__main__":
    main()
