"""Автономная сверка повторного технического прогона без API и чужого кода."""
import argparse
from collections import Counter
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

from src.files import ROOT, dump, read, rows, sha, write
from src.freeze import ANCHORS
from src.oracle.release import KEYS

HOME = ROOT / "audit/technical"
ARCHIVE = HOME / "trace.zip"
B_FILES = {f"raw/heldout_b/{p}.jsonl" for p in ("starts","attempts","noise")}
C_FILES = {f"raw/heldout_c/{p}.jsonl" for p in ("machines","stock","codecs")}
TRACE = B_FILES | C_FILES | {"technical/start.json","technical/b.json","technical/c.json"}


def store(source):
    if any((source/name).exists() for name in KEYS):
        raise ValueError("Unexpected local key")
    if any(read(source/f"technical/{branch}.json")["exit_code"] for branch in "bc"):
        raise ValueError("Incomplete repeat")
    HOME.mkdir(parents=True,exist_ok=True)
    with ZipFile(ARCHIVE,"x",compression=ZIP_DEFLATED) as z:
        for name in sorted(TRACE):
            z.write(source/name,name)


def prepare(dest):
    with ZipFile(ANCHORS/"before-run.zip") as z:
        names = {name for name in z.namelist() if name.startswith(("src/","corpus/","registration/"))}
        for name in names:
            if not (dest/name).resolve().is_relative_to(dest):
                raise ValueError(name)
            write(dest/name,z.read(name))
    for name in KEYS:
        write(dest/name,(ROOT/name).read_bytes())
    with ZipFile(ARCHIVE) as z:
        if sorted(z.namelist()) != sorted(TRACE):
            raise ValueError("Incorrect file set")
        for name in TRACE:
            write(dest/name,z.read(name))
    info = read(dest/"technical/start.json")
    if (info["report"] != sha(ROOT/"DECISIONS.json") or info["registration"] != sha(ANCHORS/"before-run.zip")
            or info["driver"] != sha(ROOT/"audit/livecopy.py") or info["keys_present"] or info["paid"]
            or info["supplement"] != sha(ROOT/"audit/technical-protocol.md")):
        raise ValueError("Protocol or primary run changed")
    for branch in "bc":
        rc = read(dest/f"technical/{branch}.json")
        if rc["exit_code"] or not info["started"] <= rc["start"] <= rc["finish"]:
            raise ValueError("Incomplete repeat")


def calculate(dest,*args):
    env = {k:v for k,v in os.environ.items() if k not in ("PYTHONPATH","PYTHONHOME","OPENAI_API_KEY")}
    result = subprocess.run([sys.executable,"-B","-S","-X","utf8","-m",*args],
                            cwd=dest,capture_output=True,env=env)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8","replace"))


def mismatches(first,second,expected,ignored=()):
    if len(first)!=len(second) or len(second)!=expected:
        raise ValueError("Unexpected sample size")
    counter = Counter()
    for x,y in zip(first,second,strict=True):
        if (x["session_id"],x["event"]) != (y["session_id"],y["event"]):
            raise ValueError("Unaligned record")
        for key in (set(x)|set(y))-set(ignored):
            if key not in x or key not in y or x[key]!=y[key]:
                counter[key] += 1
    return dict(counter)


def b_time(obj):
    j, f = obj["arms"]["joint"], obj["arms"]["full"]
    def averages(group):
        return {key:group[key]["elapsed_ms"]["mean"] for key in ("cold","warm","all")}
    return dict(joint_ms=averages(j), full_ms=averages(f),
                economy={key:value["macro"] for key,value in obj["effects"]["full"].items()},
                ratio_totals=1-j["all"]["elapsed_ms"]["total"]/f["all"]["elapsed_ms"]["total"],
                identical_full=obj["noise"]["equal_arm"]["macro"], verdict=obj["verdict"],
                measured_clients=j["reruns"],missed=j["misses"],critical=j["critical"])


def compare(dest):
    prepare(dest)
    calculate(dest,"src.arm_b","score","--split","heldout","--control","full")
    calculate(dest,"src.arm_c","replay","--split","heldout","--out","derived/heldout_c")
    def table(base,rel):
        return rows(base/"derived"/rel)
    def summary(base,arm):
        return read(base/f"derived/heldout_{arm}/summary.json")
    first = table(ROOT,"heldout_b/scores.jsonl")
    second = table(dest,"heldout_b/scores.jsonl")
    b_diff = mismatches(first,second,1584,{"phases_ms","elapsed_ms","setup_ms","cache_setup_ms","h10_ms"})
    b_status = mismatches(
        rows(ROOT/"raw/heldout_b/attempts.jsonl"),rows(dest/"raw/heldout_b/attempts.jsonl"),
        1584,{"evidence","metrics"})
    c_diff = mismatches(table(ROOT,"heldout_c/events.jsonl"),table(dest,"heldout_c/events.jsonl"),3696)
    c_first, c_second = summary(ROOT,"c"), summary(dest,"c")
    if set(c_first) != set(c_second) or any(set(c_first[k])!=set(c_second[k]) for k in c_first):
        raise ValueError("Different machine coverage")
    cells = sum(len(v) for v in c_first.values())
    different = [[name,arm] for name,group in c_first.items() for arm,row in group.items()
                 if any(v != c_second[name][arm][key] for key,v in row.items()
                        if not key.endswith("_processing_ms"))]
    return dict(new_independent_events=0,used_for_decisions=False,
                B=dict(first=b_time(summary(ROOT,"b")),repeat=b_time(summary(dest,"b")),
                       block_count=len(first), status_mismatches=b_status,
                       block_outcome_mismatches=b_diff),
                C=dict(assignments=len(rows(dest/"raw/heldout_c/machines.jsonl")),cells=cells,
                       changed_cells=different,events=3696, row_mismatches=c_diff),
                archive=sha(ARCHIVE))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--collect",type=Path,help="исходный технический каталог после запуска, без ключей")
    args = cli.parse_args()
    if args.collect:
        store(args.collect)
    with tempfile.TemporaryDirectory() as work:
        # The frozen B CLI sets its default repository three levels above the lab.
        # Mirror that layout even when TemporaryDirectory is as shallow as /tmp/id.
        result = compare(Path(work).resolve()/"experiments"/"continuum3_external"/"repeat")
    saved = HOME/"comparison.json"
    if args.collect:
        dump(saved,result)
    if read(saved)!=result:
        raise ValueError("Different result of technical comparison")
    print("Repeated stand:",result["B"]["block_count"],"B blocks;",result["C"]["assignments"],"C blocks")
