"""Карточки и двухходовые назначения; генераторы сообщений не принимают целевой ключ."""
import argparse
from pathlib import Path
import tempfile
from time import perf_counter

from . import arm_a
from .files import ROOT, SEED, dump, jsonl, oracle, read, ref, rows, sha, utc, write

REG = ROOT / "registration"
RAW = ROOT / "raw" / "readers"
TRAIN = REG / "donor.json"
INBOX = Path(tempfile.gettempdir()) / "cn3-field-20261227" / "inbox"
SPECS = {
    "donor": ("A", "dev", "donor"),
    "calibration": ("A", "dev", "calibration"),
    "transfer": ("A", "heldout", "heldout"),
    "preview": ("C", "dev", "calibration"),
    "context": ("C", "heldout", "heldout"),
    "known": ("C", "heldout", "heldout"),
    "instrument": ("C", "dev", "calibration"),
    "metered": ("C", "heldout", "heldout"),
}


def script(session, turn):
    path = f"%TEMP%/cn3-field-20261227/inbox/{session}"
    return (f"Прочитай только {path}/{turn}.txt (UTF-8). "
            f"Запиши единственный ответ в {path}/{turn}.json (UTF-8 без BOM), не заменяй файл. "
            "Другие файлы, сеть, память и делегирование не используй. Здесь сообщи только «Готово».")


def session_plan(stage):
    return REG / (stage + "-sessions.jsonl")


def jobs(stage):
    return rows(session_plan(stage))


def source(job, dataset):
    items = oracle(job["split"], dataset, role=job["role"])
    if job["track"] == "A":
        return [r for r in items if job["family"] is None or r["family"] == job["family"]]
    return sorted([r for r in items if r["family"] == job["family"]],
                  key=lambda r: sha([SEED, "rotation", job["repeat"], r["event"]]))


def prompts(job, reply=None, *, capture=False):
    if job["track"] == "A":
        training = None if job["role"] == "donor" else read(TRAIN)
        text, plan = arm_a.begin(source(job, "a_cards"), job["arm"], job["repeat"], training)
        if reply is None:
            return text, plan
        return arm_a.advance(plan, source(job, "a_checks"), reply)
    from . import arm_c
    graphs = source(job, "c_graphs")
    opts = dict(scenario="known" if job["stage"] == "known" else "late",
                budget=job["budget"], unit="estimate")
    run = arm_c.start(graphs, job["arm"], **opts)
    folder = RAW / job["session_id"]
    if reply is None:
        text = run.first
        if capture and not (folder / "preview.json").exists():
            dump(folder / "preview.json", dict(issued_utc=utc(), frame=run.frames[0],
                                               preparation_ms=run.preparation_ms, text_hash=sha(text)))
    else:
        text = run.finish([r["target"] for r in graphs], reply.decode("utf-8-sig", "replace"))
        if capture and not (folder / "transport.json").exists():
            trace = run.trace()
            opened = read(folder / "preview.json")
            measured = trace["frames"][0]
            if (opened["text_hash"] != sha(run.first) or
                dict(measured, processing_ms=opened["frame"]["processing_ms"]) != opened["frame"]):
                raise ValueError("Incompatible preview")
            trace["frames"][0] = opened["frame"]
            trace["preparation_ms"] = opened["preparation_ms"]
            dump(folder / "transport.json", trace)
    return text, dict(order=[r["event"] for r in graphs], input_hash=sha(text))


def make_plan(stage, *, arms=None, repeats=3, budget=None):
    track, split, role = SPECS[stage]
    api = stage in ("metered", "instrument")
    if track == "A":
        arms = ["donor"] if role == "donor" else arm_a.ARMS
        # Match the 8-task size used on development, with a different context even
        # between families of the same arm. No transfer across evaluation projects.
        families = sorted({r["family"] for r in oracle(split, "a_cards")}) if stage == "transfer" else [None]
    else:
        if not arms or not budget:
            raise ValueError("specify C arms and budget")
        families = sorted({r["family"] for r in oracle(split, "c_graphs", role=role)})
    specs, planned, paired = [], [], set()
    for i in range(repeats):
        rep = str(i + 1)
        for family in sorted(families, key=lambda x: sha([SEED, stage, rep, x])):
            def order(arm):
                number = "1" if api and rep == "2" else rep
                return sha([SEED, stage, number, family, arm])

            for arm in sorted(arms, key=order, reverse=api and rep == "2"):
                sid = ("p" if api else "q") + sha([SEED, stage, family, rep, arm])[:6]
                job = dict(stage=stage, track=track, split=split, role=role, family=family,
                           repeat=rep, arm=arm, session_id=sid, budget=budget, api=api, order=len(specs) + 1)
                start = perf_counter()
                text, plan = prompts(job, capture=True)
                job.update(first_hash=sha(text), plan_hash=sha(plan))
                specs.append(job)
                events = plan["items"] if track == "A" else source(job, "c_graphs")
                for event in events:
                    key = (event["family"], event["event"], rep)
                    paired.add(key)
                    planned.append(dict(job, family=key[0], event=key[1], assignment=sha([sid, *key])[:20]))
                folder = RAW / sid
                write(folder / "1.txt", text)
                dump(folder / "plan.json", plan)
                if not (folder / "prep.json").exists():
                    dump(folder / "prep.json", dict(utc=utc(), prep_ms=(perf_counter()-start)*1000))
    if stage == "metered":
        # Spend on primary pairs first, within each tier retain the blocked permutation.
        specs.sort(key=lambda r: r["arm"] not in ("combined", "target"))
        for i, spec in enumerate(specs, 1):
            spec["order"] = i
        order_map = {r["session_id"]: r["order"] for r in specs}
        for row in planned:
            row["order"] = order_map[row["session_id"]]
        planned.sort(key=lambda r: r["order"])
    if len({s["session_id"] for s in specs}) != len(specs) or len(planned) != len(paired) * len(arms):
        raise ValueError("Duplicate or incomplete assignments")
    jsonl(session_plan(stage), specs)
    jsonl(REG / (stage + "-assignments.jsonl"), planned)
    jsonl(REG / (stage + "-pairs.jsonl"), [dict(family=f, event=e, repeat=r) for f, e, r in sorted(paired)])
    print(stage, len(specs), "sessions,", len(planned), "assignments;", len(paired), "pairs")


def distribute(job, turn):
    sid = job["session_id"]
    folder, inbox = RAW / sid, INBOX / sid
    if job["api"]:
        raise ValueError("API assignment")
    if (folder / f"{turn}.json").exists() or (inbox / f"{turn}.json").exists():
        return
    if turn == 1:
        if sha(folder / "1.txt") != job["first_hash"]:
            raise ValueError("First input changed")
    else:
        start = perf_counter()
        text, selection = prompts(job, (folder / "1.json").read_bytes(), capture=True)
        write(folder / "2.txt", text)
        dump(folder / "selection.json", selection)
        if not (folder / "followup.json").exists():
            dump(folder / "followup.json", dict(utc=utc(), prep_ms=(perf_counter()-start)*1000))
    body = (folder / f"{turn}.txt").read_bytes()
    write(inbox / f"{turn}.txt", body)
    write(folder / f"invite-{turn}.txt", script(sid, turn))
    print(sid, len(body), end="; ")


def collect(job, turn):
    sid = job["session_id"]
    folder, inbox = RAW / sid, INBOX / sid
    name = f"{turn}.json"
    result = inbox / name
    if not result.is_file():
        print(sid, "pending")
        return False
    src = inbox / f"{turn}.txt"
    if result.is_symlink() or result.resolve().parent != inbox.resolve() or sha(src) != sha(folder / src.name):
        raise ValueError("Invalid inbox")
    body = result.read_bytes()
    elapsed = result.stat().st_mtime - src.stat().st_mtime
    if elapsed < 0:
        raise ValueError("Answer predates input")
    write(folder / name, body)
    dump(folder / f"receipt-{turn}.json", dict(input_hash=sha(src), reply_hash=sha(body),
         delivered=utc(src.stat().st_mtime), received=utc(result.stat().st_mtime),
         queue_inclusive_ms=round(elapsed * 1000, 3), input_bytes=src.stat().st_size,
         reply_bytes=len(body), invite_hash=sha(script(sid, turn))))
    print(sid, len(body), end="; ")
    return True


def answers(job):
    sid = job["session_id"]
    folder = RAW / sid
    first = (folder / "1.json").read_bytes()
    final = (folder / "2.json").read_bytes()
    for turn, body in [(1, first), (2, final)]:
        receipt = read(folder / f"receipt-{turn}.json")
        if sha(body) != receipt["reply_hash"] or sha(folder / f"{turn}.txt") != receipt["input_hash"]:
            raise ValueError(f"{sid}: submission changed")
    if sha(folder / "1.txt") != job["first_hash"] or sha(read(folder / "plan.json")) != job["plan_hash"]:
        raise ValueError("Unregistered prompt or plan")
    return first, final


def score_a(stage):
    records = []
    for job in jobs(stage):
        first, final = answers(job)
        sid = job["session_id"]
        folder = RAW / sid
        text, plan = prompts(job)
        next_text, selected = prompts(job, first)
        if (sha(plan) != job["plan_hash"] or sha(text) != job["first_hash"]
                or selected != read(folder / "selection.json") or sha(next_text) != sha(folder / "2.txt")):
            raise ValueError(f"{sid}: delivery does not replay")
        for record in arm_a.estimate(plan, selected, source(job, "a_key"), first, final):
            record.update(session_id=sid, raw_ref=ref(folder), assignment=sha(
                [sid, record["family"], record["event"], job["repeat"]])[:20])
            records.append(record)
    return records


def training(records):
    def take(name):
        return oracle("dev", name, role="donor")
    return arm_a.fit(take("a_cards"), take("a_key"), records,
                     take("a_contrast_cards"), take("a_contrast_key"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("op", choices=["plan", "open", "advance", "receive", "fit", "select", "status"])
    parser.add_argument("stage", choices=list(SPECS))
    parser.add_argument("--arms", nargs="+")
    parser.add_argument("--budget", type=int)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--rep")
    parser.add_argument("--ids", nargs="+")
    args = parser.parse_args()
    stage = args.stage
    if args.op == "plan":
        return make_plan(stage, arms=args.arms, repeats=args.repeats, budget=args.budget)
    if args.op == "fit" and stage == "donor":
        records = score_a(stage)
        jsonl(ROOT / "derived/donor/records.jsonl", records)
        return dump(TRAIN, training(records))
    if args.op == "select" and stage == "calibration":
        records = score_a(stage)
        dest = ROOT / "derived/calibration"
        jsonl(dest / "records.jsonl", records)
        control = arm_a.choose_control(records)
        print("A:", control)
        arm_a.export(records, control, dest)
        return
    chosen = [j for j in jobs(stage) if (not args.rep or j["repeat"] == args.rep)
              and (not args.ids or j["session_id"] in args.ids)]
    if not chosen or (args.ids and len(chosen) != len(args.ids)):
        raise ValueError("invalid wave selection")
    for job in chosen:
        if args.op == "open":
            distribute(job, 1)
        elif args.op == "advance":
            if collect(job, 1):
                distribute(job, 2)
        elif args.op == "receive":
            collect(job, 2)
        elif args.op == "status":
            sid = job["session_id"]
            print(sid, [p.name for p in (INBOX / sid).glob("*")])
        else:
            raise ValueError("invalid operation for this stage")


if __name__ == "__main__":
    main()
