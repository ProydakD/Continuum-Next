"""Только после закрытия ответов: аудит исходных строк и парный пересчёт."""

from collections import Counter, defaultdict
from fractions import Fraction
import hashlib

from .controller import certified, original, reveal
from .ledger import Index, digest, encode, read, require, write
from .policy import ARMS, BASES, Model
from .runner import BACKENDS, answer_one
from .storage import observations


def _check_plans(job, plans):
    visible = job["visible"]
    model = Model(visible)
    require(plans["lineage"] == model.lineage(), "lineage")
    require(set(plans["arms"]) == set(ARMS), "plan arms")
    history = visible["history"]
    events = list(observations(history))
    for arm, plan in plans["arms"].items():
        if "missing" in plan:
            require(arm in BACKENDS and arm not in plans["storage"] and set(plan) == {"missing"},
                    "missing plan without IO failure")
            continue
        if arm in BACKENDS:
            profile = plans["storage"][arm]
            require(profile["history_sha256"] == digest(history) and profile["rev"] == len(events)
                    and profile["input_sha256"] == digest(events), "wrong history")
            if arm == "PROV":
                metrics = profile["metrics"]
                require(metrics["version"] == "2.7.2" and metrics["calls"]["handoff"] > 0
                        and metrics["calls"]["checkpoint_task"] > 0, "missing FULL")
        expected = Model(visible, exhaustive=True) if arm == "EXHAUSTIVE" else model
        require(plan == expected.plan(arm), f"decision mismatch: {arm}")


def _metric(labels, proof):
    if labels["variant"] != "main":
        return None
    if labels["kind"] == "clean":
        return "II_guard"
    if proof["solvable"]:
        return "II"
    return None


def _project(record, arm, proof, plans, readings, runs):
    labels = record["private"]
    prior = plans["arms"][arm]
    receipt = readings["arms"][arm]
    outcome = runs["arms"][arm]
    probe = receipt["probe"] if receipt else None
    leaf = proof["before"]
    if receipt:
        leaf = next((leaf for leaf in proof["after"][probe] if leaf["reading"] == receipt["value"]),
                    dict(answer=None, faults=None, worlds=[]))
    missing = outcome.get("missing")
    if not missing:
        require(outcome["survivors"] == len(leaf["worlds"]), "world count after probe")
        require(prior["worlds"] == len(proof["worlds"]), "world count before probe")
        require(arm == "REFUSE" or outcome["faults"] == leaf["faults"], "unproved localization")
        if probe:
            branches = [[b["reading"], b["answer"]] for b in proof["after"][probe]]
            require(branches == outcome["counterfactual"], "incorrect counterfactual")
    actual, proved = proof["answer"], leaf["answer"]
    proposed, accepted = outcome.get("proposal"), outcome.get("accepted")
    justified = proof["member"] and proved is not None
    faulty, accused = proof["faults"], outcome.get("faults")
    error = accepted is not None and accepted != actual
    unsupported = accepted is not None and (not justified or accepted != proved)
    solved = accepted is not None and not error and not unsupported
    # Вторичный контрфактический отзыв только названного первоисточника.
    # Число физических незатронутых опор; реальный отзыв в controls отдельный.
    independent, retained = set(), set()
    for origin, i, _, copies in plans["lineage"]["groups"]:
        for rid in copies:
            physical = labels["origins"][rid]
            if physical not in faulty:
                independent.add((physical, i))
                if origin not in (accused or ()):
                    retained.add((physical, i))
    positions = [i for _, i, _, copies in plans["lineage"]["groups"]
                 if any(key in proof["physical_errors"] for key in copies)]
    return dict(trial=plans["trial"], arm=arm, project=record["project"], case=record["case"],
                family=labels["family"], kind=labels["kind"], access=labels["access"],
                variant=labels["variant"], metric=_metric(labels, proof), positions=sorted(set(positions)),
                member=proof["member"], solvable=proof["solvable"], budget_only=proof["budget_only"],
                indistinguishable=proof["indistinguishable_pair"] is not None, empty=not proof["worlds"],
                probe=probe, cost=receipt["cost"] if receipt else 0, missing=missing,
                needed=outcome.get("needed", False), truth=actual, proof=proved, proposal=proposed,
                accepted=accepted, wrong_proposal=proposed is not None and proposed != actual,
                wrong_prior=prior.get("prior") is not None and prior["prior"] != actual,
                error=error, unsupported=unsupported, solved=solved, required=proved is None,
                localizable=bool(faulty and leaf["faults"] is not None and proof["member"]),
                faults=faulty, accused=accused, false_charge=bool(accused and accused != faulty),
                localized=bool(faulty and accused == faulty == leaf["faults"] and proof["member"]),
                unaffected=len(independent), retained=len(retained))


def _ratio(num, den):
    return num / den if den else None


class Totals:
    def __init__(self):
        self.groups = defaultdict(Counter)
        self.projects = defaultdict(lambda: defaultdict(Counter))
        self.examples = {}
        self.profile = Counter()
        self.calls = Counter()

    def storage(self, plans):
        for arm, profile in plans["storage"].items():
            self.profile[arm + "_histories"] += 1
            self.profile[arm + "_elapsed_ns"] += profile["elapsed_ns"]
            if arm == "PROV":
                m = profile["metrics"]
                self.calls.update(m["calls"])
                self.profile.update(store_ns=m["store_ns"], adapter_ns=m["adapter_ns"])

    def example(self, tag, event, size):
        key = (size, event["trial"])
        if tag not in self.examples or self.examples[tag][0] > key:
            self.examples[tag] = key, dict(trial=event["trial"], project=event["project"],
                                           case=event["case"], visible_bytes=size)

    def add(self, event, reference, size):
        arm, metric = event["arm"], event["metric"]
        mode, kind, access = event["variant"], event["kind"], event["access"]
        proposed, accepted = event["proposal"] is not None, event["accepted"] is not None
        done, solved = not event["missing"], int(event["solved"])
        counts = dict(n=1, done=int(done), solved=solved, accepted=int(accepted),
                      proposed=int(proposed), stopped=int(done and not accepted),
                      prevented=int(done and proposed and not accepted),
                      mandatory_stop=int(done and event["required"] and not accepted),
                      probes=int(event["probe"] is not None), accused=int(bool(event["accused"])),
                      extra_stop=int(done and not event["required"] and not accepted),
                      faulty=int(bool(event["faults"])), excluded_truth=int(not event["member"]))
        for key in ("cost","solvable","wrong_proposal","wrong_prior","error","unsupported",
                    "required","localizable","localized","false_charge","unaffected","retained",
                    "needed","budget_only","indistinguishable","empty"):
            counts[key] = int(event[key])
        slices = ["all", mode, f"{mode}/{kind}/{access}"]
        if mode != "hidden":
            slices.append("within_model")
        if metric:
            slices.extend((metric, metric + "/" + event["family"]))
            cohort = self.projects[metric, event["project"], arm][event["family"]]
            cohort.update(n=1, solved=solved, done=int(done), cost=event["cost"])
            if not done:
                cohort["missing/" + event["missing"]] += 1
        for i in event["positions"]:
            slices.append(f"{mode}/{event['family']}/position-{i}")
        for key in slices:
            self.groups[key, arm].update(counts)
        for key in ("error", "unsupported", "wrong_proposal", "false_charge"):
            if event[key]:
                self.example(f"{mode}/{arm}/{key}", event, size)
        if reference["solved"] != event["solved"]:
            sign = "wins" if reference["solved"] else "loses"
            self.example(f"{mode}/PROV-{sign}/{arm}", event, size)
        if event["accepted"] != reference["accepted"] or event["probe"] != reference["probe"]:
            self.example(f"{mode}/different-action/{arm}", event, size)

    def summarize(self):
        tables = defaultdict(dict)
        for (name, arm), counts in self.groups.items():
            n, accepted = counts["n"], counts["accepted"]
            tables[name][arm] = dict(counts,
                wrong_per_assignment=_ratio(counts["wrong_proposal"], n),
                wrong_per_proposal=_ratio(counts["wrong_proposal"], counts["proposed"]),
                errors_per_assignment=_ratio(counts["error"], n),
                errors_per_accepted=_ratio(counts["error"], accepted),
                localization_precision=_ratio(counts["localized"], counts["accused"]),
                localization_recall=_ratio(counts["localized"], counts["localizable"]),
                accuracy_if_accepted=_ratio(counts["solved"], accepted))
        return tables

    def mean(self, metric, project, arm, key):
        groups = self.projects[metric, project, arm]
        require(set(groups) == {"mesh", "ring"}, "empty family")
        return sum(Fraction(c[key], c["n"]) for c in groups.values()) / len(groups)

    def selection(self, roster):
        return {arm: {key: str(sum(self.mean("II", project, arm, key) for project in roster)
                                / len(roster)) for key in ("solved", "cost")} for arm in BASES}

    def stats(self, roster, baseline):
        for project in roster:
            for metric in ("II", "II_guard"):
                record = dict(project=project, metric=metric, candidate="PROV", baseline=baseline)
                for side, arm in (("a", "PROV"), ("b", baseline)):
                    groups = self.projects[metric, project, arm]
                    totals = sum(groups.values(), Counter())
                    require(record.setdefault("n", totals["n"]) == totals["n"], "denominator")
                    value = self.mean(metric, project, arm, "solved")
                    record[side] = float(value)
                    record[side + "_sum"] = totals["solved"]
                    if totals["done"] != totals["n"]:
                        completion = self.mean(metric, project, arm, "done")
                        record[side + "_done"] = totals["done"]
                        record[side + "_completion"] = float(completion)
                        record[side + "_missing"] = {k[8:]: v for k, v in totals.items()
                                                     if k.startswith("missing/")}
                        record[side + "_lo"] = float(value)
                        record[side + "_hi"] = float(value + 1 - completion)
                yield record


def winner(selection):
    require(set(selection) == set(BASES), "incomplete baseline set")
    return min(BASES, key=lambda a: (-Fraction(selection[a]["solved"]),
                                    Fraction(selection[a]["cost"]), a))


def score(path, out, recount=None, public=None, partial=False):
    public = public or out / "public"
    dest = recount or out
    if recount:
        dest.mkdir(parents=True)
    manifest = read(out / "manifest.json")
    totals = Totals()
    mismatches = 0
    with (Index(public / "assignments.jsonl") as jobs, Index(public / "plans.jsonl") as plans,
          Index(public / "readings.jsonl") as readings, Index(public / "runs.jsonl") as runs,
          Index(out / "private/certificates.jsonl") as certs, (dest / "events.jsonl").open("xb") as log):
        jobs.match(plans, readings, runs, certs)
        index = original(path, out, jobs)
        # Пересчёт в каноническом порядке исходных назначений.
        ordered = {trial: index[trial] for trial in sorted(index)}
        for certificate in certified(ordered):
            trial = certificate["trial"]
            require(digest(certificate) == certs.stamps[trial], "certificate mismatch: " + trial)
            job, plan, measured, run = jobs[trial], plans[trial], readings[trial], runs[trial]
            _check_plans(job, plan)
            require(digest(reveal(trial, index[trial], plan)) == digest(measured), "receipt: " + trial)
            require(digest(answer_one(job, plan, measured)) == digest(run), "outcome: " + trial)
            totals.storage(plan)
            for record in (plan, run):
                if record["arms"]["PROV"] != record["arms"]["SQL"]:
                    mismatches += 1
                    break
            events = {arm: _project(index[trial], arm, certificate["proof"], plan, measured, run)
                      for arm in ARMS}
            size = len(encode(job["visible"]))
            for event in events.values():
                totals.add(event, events["PROV"], size)
                log.write(encode(event) + b"\n")
    roster = read(out / "roster.json")
    if partial:
        with (dest / "events.jsonl").open("rb") as stream:
            stamp = hashlib.file_digest(stream, "sha256").hexdigest()
        packed = dict(n=len(index), mismatches=mismatches, roster=roster,
                      groups=[[list(k), c] for k, c in totals.groups.items()],
                      projects=[[list(k), c] for k, c in totals.projects.items()],
                      examples=totals.examples, profile=totals.profile, calls=totals.calls,
                      events_sha256=stamp, manifest_sha256=digest(manifest),
                      assignments=jobs.lock, runs=runs.lock)
        write(dest / "partial.json", packed)
        return digest(packed)
    return finalize(dest, manifest, roster, totals, mismatches, len(index), jobs.lock, runs.lock)


def finalize(dest, manifest, roster, totals, mismatches, cases, assignments, runs):
    if manifest["split"] == "final":
        baseline = manifest["baseline"]
        require(baseline in BASES and manifest["freeze_sha256"], "missing freeze")
    else:
        selection = totals.selection(roster)
        baseline = winner(selection)
        if manifest["split"] == "check":
            require(len(roster) >= 32, "insufficient check")
            write(dest / "freeze.json", dict(study="II", split="check", projects=len(roster),
                  selection=selection, baseline=baseline, assignments=assignments, runs=runs))
    with (dest / "stats.jsonl").open("xb") as stream:
        for record in totals.stats(roster, baseline):
            stream.write(encode(record) + b"\n")
    tables = totals.summarize()
    write(dest / "tables.json", tables)
    write(dest / "examples.json", {tag: item for tag, (_, item) in totals.examples.items()})
    profile = totals.profile
    write(dest / "storage.json", dict(profile, mismatches=mismatches, calls=totals.calls,
                                      adapter_fraction=_ratio(profile["adapter_ns"],
                                              profile["adapter_ns"] + profile["store_ns"])))
    summary = dict(baseline=baseline, projects=len(roster), mismatches=mismatches,
                   n=cases, assignments=cases * len(ARMS),
                   metrics={metric: {arm: [tables[metric][arm][key] for key in ("solved", "n", "cost")]
                                     for arm in ARMS} for metric in ("II", "II_guard")})
    write(dest / "summary.json", summary)
    return summary
