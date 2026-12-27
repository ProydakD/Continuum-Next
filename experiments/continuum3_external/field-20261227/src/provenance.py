"""Provenance without profile values, access keys, hostnames or private reasoning."""
import argparse
from datetime import datetime
import importlib.metadata
import platform
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from .files import ROOT, CONFIG, dump, jsonl, read, ref, rows, utc
from .readers import RAW, SPECS, jobs, session_plan

OBSERVED = "functions.list_agent_models: gpt-6.3-astra / xhigh; collaboration.spawn_agent returned canonical task_name, not runtime metadata"
DISCLAIMER = ("Фактические model/effort в collaboration не возвращаются. У методолога было общее "
              "самоописание GPT-6.2 Astra, не удостоверяющее ни конфигурацию вызова, ни подмену.")


def environment():
    dest = ROOT / "raw/environment"
    tools = {}
    for command in ["git", "node"]:
        res = subprocess.run([command, "--version"], capture_output=True, check=True, text=True)
        tools[command] = res.stdout.strip()
    libs = ["tiktoken", "regex", "requests", "urllib3", "certifi", "charset-normalizer", "idna"]
    deps = {name: importlib.metadata.version(name) for name in libs}
    dump(dest/"environment.json", dict(utc=utc(), python=sys.version.split()[0], sqlite=sqlite3.sqlite_version,
         platform=platform.system(), os_release=platform.release(), machine=platform.machine(),
         engine=platform.python_implementation(), tools=tools, dependencies=deps,
         local_estimator="o200k_base, ordinary text, not model usage",
         clock=dict(resolution_s=time.get_clock_info("perf_counter").resolution,
                    implementation=time.get_clock_info("perf_counter").implementation),
         ide="get_repositories(projectPath): project not open; Git/CLI fallback",
         git=read(dest/"before.json")["head"], memory_writes=False))
    dump(dest/"agents-capability.json", dict(discovery="functions.list_agent_models",
        supported_request=CONFIG, runtime_confirmation=None, source=OBSERVED,
        limitation=DISCLAIMER, accepted="collaboration.spawn_agent returns task_name"))
    (ROOT/"requirements-live.txt").write_bytes("".join(
        f"{k}=={v}\n" for k,v in sorted(deps.items())).encode())


def native_role(role):
    return dict(role, requested=CONFIG, confirmed=None, source=OBSERVED, note=DISCLAIMER)


def participant(job):
    sid = job["session_id"]
    folder = RAW / sid
    m, n = [read(folder / f"receipt-{turn}.json") for turn in (1, 2)]
    event = dict(wave=job["stage"] + "-" + job["repeat"], role="blind_reader_" + job["track"],
                 session_id=sid, arm=job["arm"], paths=[ref(folder)], requested=CONFIG, turns=2)
    if not job["api"]:
        return native_role(dict(event, id="/root/" + sid, status="completed", channel="collaboration",
            time_basis="invitation available -> first written final answer, includes orchestration",
            start_utc=m["delivered"], end_utc=n["received"], followup="collaboration.followup_task"))
    if m["model"] != n["model"] or m["effort"] != n["effort"]:
        raise ValueError(f"{sid}: changed model")
    return dict(event, id="responses/" + sid, channel="stateless_responses",
                confirmed=dict(model=m["model"], reasoning_effort=m["effort"],
                               fork_turns="none (new transcript, no previous_response_id or tools)"),
                status="completed" if all(r["status"] == "completed" for r in (m,n)) else "incomplete",
                source="HTTP 200 response.model + response.reasoning.effort; inspect api-{1,2}.json",
                call_hashes=[m["call_hash"], n["call_hash"]], start_utc=m["sent"], end_utc=n["finished"])


def roster(target):
    people = [native_role(r) for f in ("registration/researchers.jsonl", "audit/roles.jsonl")
              for r in rows(ROOT/f)]
    for stage in SPECS:
        if session_plan(stage).exists():
            people.extend(participant(j) for j in jobs(stage))
    if len({r["id"] for r in people}) != len(people):
        raise ValueError("ID reused across roles")
    for role in people:
        if (datetime.fromisoformat(role["start_utc"]) > datetime.fromisoformat(role["end_utc"])
                or not all((ROOT / path).exists() for path in role["paths"])):
            raise ValueError(role["id"])
    jsonl(target, sorted(people, key=lambda x: (x["start_utc"], x["id"])))
    print("Agent records", len(people))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("op", choices=["environment", "roster"])
    cli.add_argument("--out", type=Path, default=ROOT/"agents.jsonl")
    args = cli.parse_args()
    if args.op == "environment":
        environment()
    else:
        roster(args.out)
