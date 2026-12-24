"""Повтор H с отдельным допустимым свидетельством после A → B → A.

Драйвер и клиент первого тура не перезаписываются. Создаём в отдельном
временном каталоге версию клиента с новой процедурой remeasure, оставляя
все предварительные проверки и попытку прежнего verify_source.
"""
from pathlib import Path
import tempfile
import gzip
import time
import sys

import flow
from audit import HERE, packed, sha, version, utc


def revised_client():
    text = (HERE / "session.py").read_text(encoding="utf-8")
    a = text.index("    verification = s.verify_source(")
    b = text.index("    active = s.context(", a)
    return (text[:a] + '''    verification = safe(lambda: s.verify_source(
        key, "obs.schema", reason="Fresh live measurement",
        expected_revision=lease["revision"], conditions="local", **observed))
    after_old_check = fingerprint()
    if "error" not in verification:
        raise AssertionError("a recheck of the same evidence ID unexpectedly sufficed")
    signal = next(row for row in s.watch.observe() if row["source"] == obs["source"])
    if signal["reason"] != "verified" or signal["state"] != "measured":
        raise AssertionError(signal)
    new_evidence = dict(kind="evidence", id="obs.repeat", claim="schema", source=obs["source"],
                        text="Measured current nonnegative projection after source restoration",
                        stance="supports", project_version="v1", conditions="local", **signal["observed"])
    saved = s.checkpoint_task(key, "Finish", "New observation", entries=[new_evidence],
                              expected_revision=lease["revision"], release=False)
''' + text[b:]).replace('expected_revision=verification["revision"]', 'expected_revision=saved["revision"]').replace(
        "verification=verification, active=active", "verification=verification, check_hash=after_old_check, "
        "new_evidence=new_evidence, saved=saved, active=active").replace(
        'out["step"] = await tool', 'out["scan"] = await tool("scan", {})\n            out["step"] = await tool')


if __name__ == "__main__":
    snapshot = Path(sys.argv[1])
    start = time.perf_counter()
    source = revised_client().encode("utf-8")
    out = dict(utc=utc(), version=version(snapshot), records={}, model_calls=0, usd=0,
               scripts={k: sha((HERE / k).read_bytes()) for k in
                        ("flow.py", "session.py", "flow_02.py", "reader.py", "audit.py")},
               revised_sha256=sha(source))
    with tempfile.TemporaryDirectory(prefix="cnH-client-") as driver, \
            tempfile.TemporaryDirectory(prefix="cnH-flow-") as directory:
        flow.HERE = Path(driver)
        (flow.HERE / "session.py").write_bytes(source)
        try:
            flow.flow(Path(directory), snapshot, out)
        finally:
            out["elapsed"] = round(time.perf_counter()-start, 3)
            with gzip.open(HERE / (sys.argv[2] + ".json.gz"), "xb") as file:
                file.write(packed(out) + b"\n")
