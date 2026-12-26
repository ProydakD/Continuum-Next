"""Опережающий отпечаток против всех продолжений отчёта."""
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path("tests").resolve()))
from test_273_pairs import TARGET, current, fact, link, packet, plan, reading
from test_274_cursor import rows
from continuum_next.ledger import canonical


def historical(revision, directory):
    modules = {}
    for name in ("planning_history", "planning"):
        source = subprocess.check_output(["git", "show", f"{revision}:continuum_next/{name}.py"])
        path = Path(directory) / (name + ".py")
        path.write_bytes(source)
        spec = spec_from_file_location("continuum_next.echo_" + name, path)
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        modules[name] = module
    modules["planning"].planning_history = modules["planning_history"]
    return modules["planning"].recommend


def report(recommend, conflict):
    entries = reading("scan.b", "b", "yes")
    if conflict:
        entries += reading("alias", "a", "no")
    entries += [fact("extra", "a", "contradicts", conditions="stage")]
    past = packet("past", [plan("scan.b", "B"), plan("alias", "B")], entries)
    bindings = [link(key, "scan.b", "main") for key in ("now", "past")]
    policy = dict(workspace="lab", task_id="now", scope="service", bindings=bindings, **TARGET)
    result = recommend(current(), history=[past], objective="note_rank", policy=policy,
                       compare_history=True, **TARGET)
    assert result["next_offset"] is None
    return result


def compare(first, second):
    before, after = [list(map(canonical, rows(r))) for r in (first, second)]
    seen = []
    for pos in range(min(len(before), len(after))):
        echo = [sha256(seq[pos].encode()).digest() for seq in (before, after)]
        seen.append(dict(changed=before[pos:] != after[pos:], echo=echo[0] != echo[1],
                         leader=(first["recommended"], len(before)) != (second["recommended"], len(after)),
                         snapshot=first["snapshot"] != second["snapshot"]))
    return dict(total=len(seen), changed=sum(row["changed"] for row in seen),
                detectors={key: dict(missed=[i for i, r in enumerate(seen) if r["changed"] and not r[key]],
                                     excess=[i for i, r in enumerate(seen) if not r["changed"] and r[key]])
                           for key in ("echo", "leader", "snapshot")})


with tempfile.TemporaryDirectory() as work:
    old = historical("b0741a9e134ab46352cd19805a2048eb46646940", work)
    new = historical("e80a19d45e7eb390ac9c3c0a2fac820bc17e980e", work)
    print(json.dumps(dict(conflict=compare(report(old, True), report(new, True)),
                          same=compare(report(new, True), report(new, True)),
                          benign=compare(report(old, False), report(new, False)))))
