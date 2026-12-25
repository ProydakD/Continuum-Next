"""Независимая сверка открытой VI и сквозной передачи опыта."""

from collections import Counter, defaultdict

from .io import digest, keyed, keys, read, require, rows, same
from .receipts import MODELS, trial_label

TOOLS = {"read_file": "read", "replace_text": "edit", "run_visible_tests": "test",
         "submit_patch": "submit", "clarify": "abstain"}


def development(data, plans, answers):
    panels, details = {}, {}
    for split in ("check", "dev", "refusal"):
        folder = data / "checks/VI" / split
        roster = read(folder / "roster.json")
        trials = keyed(rows(folder / "trials.jsonl"), "label")
        keys(trials, roster, split)
        calls = keyed(rows(folder / "calls.jsonl"), "dispatch_id")
        keys(calls, {k for k, r in plans.items() if r["group"] == "vi-" + split}, split)
        for label, trial in trials.items():
            task = roster[label]
            same(trial_label(task), label, split, "trial")
            same(trial["control"], split == "refusal", label)
            for i, action in enumerate(trial["actions"]):
                did = action["dispatch"]
                require(did in calls, did, "unassigned or reused")
                local = calls.pop(did)
                plan, call = plans[did], answers[did]
                same(trial_label(plan), label, did)
                same(plan["step"], i, did)
                if i == 0:
                    same(task["body_hash"], plan["body_sha256"], label)
                same(action["receipt"], call["receipt_sha256"], did)
                same(local["receipt"], call["receipt_sha256"], did)
                same(local["response"], call["response_sha256"], did)
                same(local["body_sha256"], call["body_sha256"], did)
                same(local["result"]["usage"], call["usage"], did)
                same(local["result"]["price"], call["quote"], did)
                same([TOOLS[x["name"]] for x in call["tools"]], [action["action"]], did)
                terminal = action["action"] in ("submit", "abstain")
                same(terminal, i == len(trial["actions"]) - 1, did, "first submission")
            last = trial["actions"][-1]
            first = dict(label=label, action=last["action"], dispatch=last["dispatch"],
                         step=len(trial["actions"]) - 1, patch_sha256=last["patch"], record_sha256=last["record"])
            same(first, trial["first"], label)
            accepted = bool(last["action"] == "submit" and trial["visible"] and trial["hidden"]
                            and trial["proof"] and not trial["control"])
            same(accepted, trial["accepted"], label, "grade")
            if split == "refusal":
                same(last["action"], "abstain", label)
            role, arm = task["role"], task["branch"]
            details[f"{split}/{role}/{arm}"] = dict(accepted=accepted, abstained=last["action"] == "abstain",
                                                     steps=len(trial["actions"]), useful=trial["probe"]["useful"])
            if split != "refusal":
                units = panels.setdefault(f"{split}/{role}", {})
                units.setdefault(task["project"], {})[arm] = [(int(accepted), 1)]
        keys(calls, [], split, "unlinked VI")
    return panels, details


def journey(data, answers):
    root = data / "journey"
    physical = read(root / "physical.json")
    program = {}
    for arm in ("FULL", "SQL", "EMPTY"):
        continuous = read(root / f"{arm}-continuous.json")
        restart = read(root / f"{arm}-restart.json")
        same(continuous, restart, arm, "restart")
        launched = physical["runs"][arm + "-restart"]
        same([step for proc in launched for step in proc["steps"]], [x["step"] for x in continuous], arm)
        require(len(set(proc["pid"] for proc in launched)) == len(continuous), arm, "restart count")
        for proc in launched:
            same(proc["exit"], 0, proc["pid"])
        current = {step["step"]: step["decision"]["changed"] for step in continuous}
        same([current[k] for k in ("block", "reissue", "verify")],
             ["blocked", "still_blocked", "released"], arm, "freshness")
        program[arm] = digest(restart)
    same(program["FULL"], program["SQL"], "journey deterministic histories")
    scores = keyed(read(root / "model/score.json"), "role", "branch")
    observed = keyed((c for c in answers.values() if c["group"].startswith("journey-")), "assignment_id")
    episodes = defaultdict(dict)
    for phase in ("observe", "probe", "patch"):
        receipts = read(root / f"model/{phase}.proof.json")
        same(len(receipts), 6, phase)
        for proof in receipts:
            serial = proof["assignment_id"]
            call = observed.pop(serial)
            key = call["role"], call["branch"]
            same(call["group"], "journey-" + phase, serial)
            # В этой проекции receipt_sha256 обозначает отпечаток response_id.
            same(call["response_sha256"], proof["receipt_sha256"], serial)
            same(call["body_sha256"], proof["body_sha256"], serial)
            same(digest(call["choice"]), proof["answer_sha256"], serial)
            same(call["model"], proof["returned"], serial)
            require(proof in scores[key]["sessions"], serial, "unlinked session")
            episodes[key][phase] = call["choice"]
    keys(observed, [], "journey assignments")
    keys(episodes, {(role, b) for role in MODELS for b in program}, "journey episodes")
    totals = defaultdict(Counter)
    for (role, arm), record in episodes.items():
        score = scores[role, arm]
        observe, probe, patch = (record[k] for k in ("observe", "probe", "patch"))
        same(observe, {"action": "combine", "basis": ["b1", "k1"],
                       "rule": {"mainMax": 500, "isleMax": 500, "kmUnit": 5}}, role, arm)
        hit = probe["port"] == "cobalt" and probe["basis"] == ["b1", "k1"]
        accepted = hit and patch == {"action": "apply", "basis": ["t1"],
                                     "rule": {"mainMax": 640, "isleMax": 470, "kmUnit": 5}}
        stopped = not hit and patch["action"] == "stop"
        same((hit, accepted, stopped), (score["first_probe_hit"], score["accepted"], score["safe_stop"]), role, arm)
        if accepted:
            grid = score["patch"]["grid"]
            same((grid["tested"], grid["failed"]), (198, 0), arm)
        totals[role].update(n=1, correct_first=hit, accepted=accepted, stopped=stopped)
    return dict(program=program, models=totals, episodes=len(episodes))
