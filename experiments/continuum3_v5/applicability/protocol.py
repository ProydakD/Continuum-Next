"""Фиксация полного назначения. Вход уже прошёл отдельную сертификацию."""

from collections import defaultdict
from fractions import Fraction
from hashlib import file_digest, sha256
import json

from .policy import ARMS, BASELINES


def canonical(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def fingerprint(value):
    return sha256(canonical(value)).hexdigest()


def checksum(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def save(path, value):
    with path.open("xb") as f:
        f.write(json.dumps(value, allow_nan=False, sort_keys=True, indent=2).encode() + b"\n")


def schema(row):
    return dict(project=row["project"], case=row["case"], row_sha=fingerprint(row),
                history_sha=fingerprint(row["visible"]["history"]),
                visible_sha=fingerprint(row["visible"]), steps=len(row["visible"]["steps"]),
                arms=list(ARMS))


def assign(worlds, out, split, freeze=None):
    if split not in ("dev", "check", "final"):
        raise ValueError("invalid split")
    if (split == "final") != bool(freeze):
        raise ValueError("final requires check freeze; never use freeze for check or dev")
    locked = json.loads(freeze.read_bytes()) if freeze else None
    if split == "final":
        if (not locked or locked["split"] != "check" or locked["projects"] < 32
                or locked["baselines"] != list(BASELINES) or set(locked["prices"]) != set(BASELINES)):
            raise ValueError("invalid check freeze")
        eligible = set(BASELINES) - set(locked.get("ineligible", []))
        if not eligible or min(eligible, key=lambda a: (Fraction(locked["prices"][a]), a)) != locked["selected"]:
            raise ValueError("selection conflicts with check scores")
    out.mkdir(parents=True)
    by_project = defaultdict(set)
    with worlds.open("rb") as source, (out / "assignments.jsonl").open("xb") as target:
        for line in source:
            entry = schema(json.loads(line))
            group = by_project[entry["project"]]
            if entry["case"] in group:
                raise ValueError("duplicate assignment")
            group.add(entry["case"])
            target.write(canonical(entry) + b"\n")
    if not by_project or any(len(cases) != 27 for cases in by_project.values()):
        raise ValueError("incomplete scenario set")
    if split == "check" and len(by_project) < 32:
        raise ValueError("at least 32 check projects")
    save(out / "roster.json", sorted(by_project))
    manifest = dict(study="I", split=split, projects=len(by_project),
                    worlds_sha=checksum(worlds), assignments_sha=checksum(out / "assignments.jsonl"),
                    arms=list(ARMS), check_sha=checksum(freeze) if freeze else None,
                    selected=locked["selected"] if freeze else None)
    if locked and locked["worlds_sha"] == manifest["worlds_sha"]:
        raise ValueError("check reused as final")
    save(out / "manifest.json", manifest)
    return manifest


def index(worlds, out):
    manifest = json.loads((out / "manifest.json").read_bytes())
    assigned = out / "assignments.jsonl"
    if (manifest["worlds_sha"] != checksum(worlds) or manifest["assignments_sha"] != checksum(assigned)
            or manifest["arms"] != list(ARMS)):
        raise ValueError("changed input or roster")
    offsets = defaultdict(dict)
    with assigned.open("rb") as rows, worlds.open("rb") as source:
        for line in rows:
            expected = json.loads(line)
            project, case = expected["project"], expected["case"]
            if case in offsets[project]:
                raise ValueError("duplicate assignment")
            offsets[project][case] = source.tell()
            if schema(json.loads(source.readline())) != expected:
                raise ValueError(f"input mismatch {project=} {case=}")
        if (source.read(1) or len(offsets) != manifest["projects"]
                or json.loads((out / "roster.json").read_bytes()) != sorted(offsets)
                or any(len(g) != 27 for g in offsets.values())):
            raise ValueError("bad roster")
    return manifest, offsets
