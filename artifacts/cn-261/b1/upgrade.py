"""Дополнение B1 после основной серии: сверка wheel, индекса чужой версии и новых профилей."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import zipfile

from continuum_next import Store

here = Path(__file__).parent.resolve()
sys.path.append(str(here))
from fixtures import PLAN, SCOPE, version, write, sha
from probe import REPORT, check, read, rebuild, tid, using, blocked

wheel, baseline, target = map(lambda arg: Path(arg).resolve(), sys.argv[1:])
target.mkdir()
info = REPORT["environment"] = version("2.6.1")
REPORT["command"] = sys.orig_argv
REPORT["wheel"] = dict(sha256=sha(wheel), name=wheel.name)
package = Path(info["file"]).parent
with zipfile.ZipFile(wheel) as dist:
    digests = {name: hashlib.sha256(dist.read(name)).hexdigest() for name in dist.namelist()
               if name.startswith("continuum_next/") and name.endswith(".py")}
installed = {f.relative_to(package.parent).as_posix(): sha(f) for f in package.rglob("*.py")}
REPORT["files"] = installed
check("wheel.sources", installed == digests)
check("wheel.nonempty", len(installed) > 0)

prior = json.loads((baseline / "report.json").read_text(encoding="utf-8"))
check("legacy.writer", prior["environment"]["package"], "2.6.0")
for case, query, action in (
    ("names/names", PLAN["F1"]["positive"], "recheck"),
    ("env_pairs/pair0", PLAN["F2"]["symbol"], "use"),
    ("env_pairs/pair1", PLAN["F2"]["source"], "use"),
    ("env_pairs/detached", PLAN["F2"]["source"], "no_use"),
    ("basis/proof0", PLAN["F3"]["source"], "stale"),
):
    group = case.rsplit("/", 1)[1]
    root = target / group
    root.mkdir()
    raw = baseline / (case + ".sqlite3")
    original = sha(raw)
    db = root / raw.name
    shutil.copyfile(raw, db)
    watch = None
    if group == "proof0":
        for name in ("watch.json", "gauge.txt"):
            shutil.copyfile(raw.with_name(name), root / name)
        watch = root / "watch.json"
    store = Store(db, create=False, actor="legacy", watch=watch)
    REPORT["diagnostics"][group + ".legacy.index"] = store.audit(diagnostics=True)["index_ready"]
    result = read(store, group + ".legacy", query)
    check(group + ".preserved", sha(db), original)
    if action == "use":
        check(group + ".use", [using(result), result["decisions"][0]["text"]], [True, "Решение quay"])
    if action == "recheck":
        blocked(group + ".recheck", result, "version_different")
        check(group + ".other", result["other_matches"], 0)
    if action == "no_use":
        check(group + ".withdrawn", using(result), False)
    if action == "stale":
        blocked(group + ".stale", result, "stale", "gauge")
        check(group + ".source", [w.get("basis", {}).get("id") for w in result["warnings"]], ["probeA"] * 3)
    rebuild(store, group + ".reindex")
    check(group + ".unchanged", read(store, group + ".rebuilt", query) == result)
    check(group + ".legacy260.bytes", sha(raw), original)

failed = [r for r in REPORT["checks"] if not r["ok"]]
REPORT["summary"] = dict(total=len(REPORT["checks"]), failed=len(failed))
write(target / "report.json", REPORT)
print(json.dumps(dict(summary=REPORT["summary"], files=len(installed), failed=failed), ensure_ascii=False))
raise SystemExit(int(bool(failed)))
