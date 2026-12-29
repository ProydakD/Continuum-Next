"""Привязка закрытых данных. На хосте импортируются только зафиксированные мост и обёртка."""
from functools import lru_cache
import json
from pathlib import Path
import sys

from portable import HERE, TAGS, evaluate, require, sha


LAB = HERE.parents[1]
PRIVATE = LAB / "private" / HERE.name
PROBES = HERE.parent / "probes_p02"
BRIDGE = HERE.parent / "bridge_p02"
PROBE_REV = "7e4f403f6e30756f1cafb2224f55a6dade854bc9e8a9d05a2b9e45c2fd6b8cf1"
BRIDGE_REV = "48b025a67478103f879e0b818de437aa31210334dce258fd8368dfc11e16cfb4"
HOST = {
    PROBES / "probes.py": "84f83dfa6b58f967c40e917ad1f14643f618e94230d68a5fe1af826c27527023",
    BRIDGE / "bridge.py": "e4783ebbc712708743d5e6e77c59108e882b3ba3ebcdf5e2e737f6d6ddd22c59",
    BRIDGE / "p02_io.py": "ccc84b12b1a0fce4e6718a961529afd2a92048079057234d8c59fcb78dfc8ecd"
}


def bound():
    for path, digest in HOST.items():
        require(sha(path.read_bytes()) == digest, "host runtime")
    for folder, version in ((PROBES, PROBE_REV), (BRIDGE, BRIDGE_REV)):
        require((folder / "CURRENT").read_text("ascii").strip() == version, "unbound catalog")
    for name, folder in (("probes", PROBES), ("bridge", BRIDGE), ("p02_io", BRIDGE)):
        if name in sys.modules:
            require(Path(sys.modules[name].__file__).resolve() == folder / (name + ".py"),
                    "p02 requires a dedicated process")
    return _load()


@lru_cache(maxsize=1)
def _load():
    sys.path.insert(0, str(PROBES))
    import probes
    from p02_io import DOCKER, IMAGE

    require(IMAGE == "sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7", "image")
    require(DOCKER == [
        "docker", "run", "--pull", "never", "--network", "none", "--read-only",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "128",
        "--user", "65534:65534", "--tmpfs", "/tmp:rw,exec,nosuid,nodev,size=350m,mode=1777",
        "--cpus", "1", "--memory", "768m", "--memory-swap", "768m",
        "--log-driver", "none", "-i", "--rm",
    ], "docker limits")
    probes.bridge._catalog()
    return probes


def script(package):
    cases = [[v["sql"], v["args"]] for v in package["cases"]]
    require(tuple(v["tag"] for v in package["cases"]) == TAGS, "private case tags")
    call = (package["method"], package["dialect"], cases)
    return (HERE / "capsule_check.py").read_bytes().decode() + "\nexamine(*" + repr(call) + ")\n"


def materials(row):
    p = bound()
    path = PRIVATE / ("case-%03d-%d.json" % (row["step"], row["slot"]))
    raw = path.read_bytes()
    require(sha(raw) == row["package"], "private inputs")
    package = json.loads(raw)
    item = p._lookup(package["key"])
    require((item["step"], item["slot"], item["judge"], item["files"]) ==
            (row["step"], row["slot"], row["judge"], row["files"]), "historic entry")
    require(sha(item["key"].encode()) == row["key_sha"], "control key")
    check = script(package)
    require(sha(check.encode()) == row["probes"], "secondary inputs")
    p._check_base(item)
    return p, item, package, check


def from_control(arm, row, controls):
    p, item, package, _ = controls
    original = p.snapshot(item)[p.TARGET]
    changes = {}
    if arm != "S":
        if arm in ("R", "A"):
            spec = p.fetch(p.PRIVATE / "authored", item["authored"])
            text = spec["solutions"]["reference" if arm == "R" else "alternate"]
        else:
            text = package["negative"]
        changes[p.TARGET] = original + text.encode()
    require(p.file_digest(changes) == row["edits"]["M" if arm == "P" else arm], "replacement bytes")
    return changes


def problem(reason="technical"):
    return [[reason, reason] for _ in TAGS]


def check_once(row, controls, edits):
    p, item, _, check = controls
    report = p.bridge.check(item["base_key"], edits, check)
    if not report["ok"]:
        return problem("timeout" if "timed out" in report["output"] else "technical")
    found = [s for s in report["output"].splitlines() if s.startswith("P02_CHECK:")]
    if len(found) != 1:
        return problem()
    marks = json.loads(found[0].removeprefix("P02_CHECK:"))
    evaluate(row["cases"], marks)
    return marks
