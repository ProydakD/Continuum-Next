"""Физический перезапуск A → B перед первыми прогнозами. Без связи с рабочим профилем."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

from .. import memory, sql
from .runner import digest, encode, write_json


def event(link):
    return dict(op="put", id=link["id"], key=link["id"], scope=link["env"],
                version=link["version"], conditions=link["condition"], source=link["source"],
                source_version=link["version"], payload=link)


def open_journal(backend, db, wheel):
    if backend == "FULL":
        return memory.Journal(db, wheel=wheel)
    return sql.Journal(db)


def prepare(directory, wheel):
    histories = json.loads((directory / "histories.json").read_bytes())
    proof = dict(origin=memory.provenance(wheel), commits=[])
    for project, links in histories.items():
        for backend in ("FULL", "SQL"):
            started = time.perf_counter_ns()
            with open_journal(backend, directory / f"{project}-{backend}.db", wheel) as journal:
                for rev, link in enumerate(links, start=1):
                    request = event(link)
                    ack = journal.apply(request)
                    if ack != {"rev": rev, "repeated": False}:
                        raise ValueError(f"{backend} bad ack at {rev}")
                    proof["commits"].append(dict(project=project, backend=backend,
                                                 request=request, reply=ack))
            proof.setdefault("writes_ns", {})[project + backend] = time.perf_counter_ns() - started
    write_json(directory / "commits.json", proof)


def revoke_example(journal, link):
    # Отдельный ключ имитирует смену локального допуска; факт сам по себе не право действия.
    old = dict(event(link), id="sample.old", key="sample",
               payload=dict(link=link["id"], measurement="m1", object="o1", channel=link["old"]))
    copy = dict(old, id="sample.copy")
    new = dict(old, id="sample.new",
               payload=dict(link=link["id"], measurement="m2", object="o2", channel=1-link["old"]))
    read = dict(op="facts", key="sample")
    withdraw = dict(op="withdraw", id="revoke", target="sample.old", reason="ban")
    trace = []
    for request in [old, read, withdraw, old, read, copy, read, new, read]:
        reply = journal.query(request) if request["op"] == "facts" else journal.apply(request)
        record = dict(request=request, reply=reply)
        if request == read:
            record["current_basis_for_o2"] = [
                row["event"]["id"] for row in reply["rows"]
                if row["event"]["payload"]["measurement"] != "m1"
                and row["event"]["payload"]["object"] == "o2"]
        trace.append(record)
    replies = [x["reply"] for x in trace]
    if (replies[3] != dict(rev=replies[0]["rev"], repeated=True) or replies[4]["rows"]
            or [row["event"] for row in replies[6]["rows"]] != [copy]
            or [row["event"] for row in replies[8]["rows"]] != [copy, new]
            or [r["current_basis_for_o2"] for r in trace if r["request"] == read]
            != [[], [], [], ["sample.new"]]):
        raise ValueError("revocation/replay mismatch")
    return trace


def restart(out, temp, histories, wheel):
    write_json(temp / "histories.json", histories)
    command = [sys.executable, "-B", "-X", "utf8", "-m", __spec__.name, str(temp)]
    if wheel:
        command.extend(["--wheel", str(wheel)])
    proc = subprocess.run(command, capture_output=True, encoding="utf-8")
    write_json(out / "restart.json", dict(command=[*command[1:6], "{temporary}"]
               + (["--wheel", "{wheel}"] if wheel else []), status=proc.returncode,
               stdout=proc.stdout, stderr=proc.stderr))
    proc.check_returncode()
    proof = json.loads((temp / "commits.json").read_bytes())
    if proof["origin"] != memory.provenance(wheel):
        raise ValueError("runtime changed on restart")
    recovered = {}
    proof.update(reads=[], revocation={})
    for project, links in histories.items():
        recovered[project] = {}
        for backend in ("FULL", "SQL"):
            started = time.perf_counter_ns()
            with open_journal(backend, temp / f"{project}-{backend}.db", wheel) as journal:
                request = dict(op="facts")
                reply = journal.query(request)
                values = [r["event"]["payload"] for r in reply["rows"]]
                if (values != links or reply["rev"] != len(links)
                        or any(row["event"] != event(link) or row["rev"] != rev
                               or row["withdrawn"] is not None
                               for rev, (row, link) in enumerate(zip(reply["rows"], links), start=1))):
                    raise ValueError("restart history mismatch")
                recovered[project][backend] = encode(values)
                proof["reads"].append(dict(project=project, backend=backend, request=request,
                    reply=reply, history=digest(values), elapsed_ns=time.perf_counter_ns()-started))
                if backend not in proof["revocation"]:
                    proof["revocation"][backend] = revoke_example(journal, links[0])
    if proof["revocation"]["FULL"] != proof["revocation"]["SQL"]:
        raise ValueError("withdraw trace differs")
    write_json(out / "memory.json", proof)
    return recovered


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--wheel", type=Path)
    args = parser.parse_args()
    prepare(args.directory, args.wheel)
