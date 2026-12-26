"""План первого хода IV: только локальные ссылки и хеши, не задание транспорта."""

import argparse
import json
from pathlib import Path

from ..transport import digest, sha256
from .__main__ import CORPUS_SHA, schedule, write
from .projection import TOOLS, event, require, visible


ROLES = {"primary": "gpt-6.3-astra", "replication": "gpt-6.2-sol"}


def plan(cases, assignments, records):
    require(assignments == list(schedule(cases, False)), "assignment drift")
    tasks = {case["case"]: case for case in cases}
    for item, record in zip(assignments, records, strict=True):
        identity = {key: item[key] for key in ("project", "case", "arm", "repeat", "snapshot")}
        require(all(record[key] == value for key, value in identity.items()), "foreign context")
        task = tasks[item["case"]]
        require(task["permissions"]["transfer"] is False, "permissions changed; review first")
        observations = [event(obs, i) for i, obs in enumerate(task["observations"], 1)]
        known = {obs["id"]: obs for obs in observations}
        selected = [known[key] for key in record["facts"]]
        body = visible(task, selected)
        require(digest(body) == record["visible_sha256"] and digest(selected) == record["packet_sha256"],
                "changed initial context")
        for role, model in ROLES.items():
            row = dict(identity, series="IV", split=item["split"], panel=item["panel"],
                       policy=item["policy"], role=role, requested_model=model, effort="xhigh",
                       schema="IV/local-only/1", round=1, initial_sha256=digest(body),
                       history_sha256=digest(selected), tools_sha256=digest(TOOLS),
                       requirement_sha256=digest(task["requirement"]),
                       permissions_sha256=digest(task["permissions"]),
                       state="owner_hold", transfer=False, eligible_for_transport=False,
                       reason="local_corpus_only", owner="coordinator")
            yield dict(row, local_id=digest(row))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="Уже завершённый локальный пилот")
    parser.add_argument("--index", type=Path, required=True)
    args = parser.parse_args()
    data = args.index.read_bytes()
    require(sha256(data) == CORPUS_SHA, "IV/1 corpus changed")
    root = args.out
    seal = json.loads((root / "seal.json").read_bytes())
    raw = (root / "assignments.jsonl").read_bytes()
    require(sha256(raw) == seal["assignments_sha256"], "changed schedule")
    assignments = [json.loads(line) for line in raw.splitlines()]
    require(len(assignments) == seal["count"], "missing context")
    records = [json.loads(line) for line in (root / "events.jsonl").read_bytes().splitlines()]
    rows = list(plan(json.loads(data)["cases"], assignments, records))
    write(root / "local-only.jsonl", rows)
    print("IV local only:", len(rows), "blocked; transport eligible: 0")


if __name__ == "__main__":
    main()
