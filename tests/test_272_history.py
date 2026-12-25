"""Переносится голос метода, а не глобальная оценка тезиса."""
from hashlib import sha256
from itertools import permutations
import unittest

from continuum_next.ledger import Ledger, canonical
from continuum_next.planning import recommend
from test_270_planning import HYPOTHESES, TARGET, choose, measurement, packet, plan, policy, withdraw


OLD = "build:1"
CONFLICT = "conflicting_evidence"


def pairwise_reference(history):
    """Малые истории одного метода. Читаем факты, не оценки Ledger или applicability.

    Целевые попытки однознаковые. Дополнительные попытки проверяют, что факт
    учитывается независимо от наличия и состояния его привязки.
    """
    task = history["task"]
    claims = {c["id"]: c for c in history["claims"]}
    facts = [e for e in history["evidence"] if not e["withdrawal"]]

    def version(e):
        inherited = None if "rule" in task and e["claim"] != "rule" else task.get("version")
        return e.get("project_version", inherited)

    def environment(e):
        return e.get("conditions") or e.get("verification", {}).get("conditions")

    def disjoint(e):
        project = version(e)
        env = environment(e)
        if not project or project == "git:unresolved" or not env:
            return False
        complete = claims[e["claim"]].get("complete_basis", task.get("complete_basis", False))
        return env != TARGET["conditions"] or (not complete and project != TARGET["version"])

    def proven(key, *, local):
        # У предпосылки сохраняется глобальное право вето, даже вне целевого среза.
        proofs = [e for e in facts if e["claim"] == key]
        return (all(e["stance"] == "supports" for e in proofs)
                and any(not local or (version(e) == TARGET["version"] and environment(e) == TARGET["conditions"])
                        for e in proofs)
                and all(proven(parent, local=local) for parent in claims[key]["requires"]))

    def blocked(e):
        claim = claims[e["claim"]]
        supported = {f["claim"] for f in facts if f["stance"] == "supports"}
        if e["claim"] in supported and supported.intersection(claim["alternatives"]):
            return CONFLICT
        if not all(proven(parent, local=False) for parent in claim["requires"]):
            return "needs_revalidation"
        if not all(proven(parent, local=True) for parent in claim["requires"]):
            return "prerequisite"
        for other in facts:
            if other["claim"] == e["claim"] and other["stance"] != e["stance"] and not disjoint(other):
                return CONFLICT
        return None

    rows = {}
    votes = {}
    for attempt in history["attempts"]:
        if attempt["experiment"] != "read-b":
            continue
        proof = next(e for e in facts if e["id"] == attempt["evidence_id"])
        issue = blocked(proof)
        if issue:
            rows[attempt["id"]] = (False, issue, None)
            continue
        source = proof["source"]
        if source in votes:
            previous, label = votes[source]
            rows[previous] = (False, "duplicate_source", label)
        vote = "hit" if proof["stance"] == "supports" else "miss"
        votes[source] = (attempt["id"], vote)
        rows[attempt["id"]] = (True, "counted", vote)

    if any(issue == CONFLICT for _, issue, _ in rows.values()):
        return rows, None, CONFLICT, None
    hits = sum(label == "hit" for _, label in votes.values())
    sources = len(votes)
    winner = "read-b" if 2 * hits > sources else "read-a"
    return rows, winner, "ranked", (hits, sources, f"{hits + 1}/{sources + 2}")


def scenarios(hit):
    """Группы — атомарные публикации. Переставляем группы, а не поля факта."""
    def contrary(key, **changes):
        return measurement("b", key, hit=not hit, **changes)[0]

    stage = [contrary("stage", conditions="stage")]
    old = [contrary("old", project_version=OLD)]
    same = [contrary("same")]
    yield "other_env", [stage], {}
    yield "other_version", [old], {}
    yield "same", [same], {}
    yield "same_source_local_veto", [[contrary("shared", source="primary")]], {}
    yield "same_instrument_and_source", [stage, [contrary("shared", source="primary", project_version=OLD)]], {}
    yield "other_instrument_only", [[contrary("meter", version="instrument:4")]], {}
    yield "unknown_project", [[contrary("unknown", project_version="git:unresolved")]], {}
    yield "both_different", [[contrary("foreign", project_version=OLD, conditions="stage")]], {}
    yield "two_slices", [stage, old], {}
    yield "local_veto", [same, stage], {}
    yield "different_instrument_and_local_veto", [old, [contrary("meter", version="instrument:4")]], {}
    yield "different_claim", [old, [contrary("extra", claim="c")]], {}
    for source in ("primary", "second"):
        repeat = measurement("b", "repeat", source=source, hit=hit)
        yield "repeat_" + source, [stage, repeat], {}
    inherited = contrary("inherits")
    del inherited["project_version"]
    yield "inherited", [[inherited]], {}
    yield "inherited_old", [[inherited]], dict(version=OLD)
    yield "rule_prerequisite", [[inherited]], dict(version=OLD, rule={})
    no_env = contrary("uncertain")
    del no_env["conditions"]
    yield "missing_conditions", [stage, [no_env]], {}
    for env in ("stage", TARGET["conditions"]):
        check = dict(kind="verification", target=no_env["id"], verdict="checked",
                     version=no_env["version"], conditions=env, reason="Сверка прибора")
        yield "checked_" + env, [[no_env, check]], {}
    for coord in (TARGET, dict(TARGET, version=OLD), dict(TARGET, conditions="stage")):
        proof, trial = measurement("b", "outside", hit=not hit, project_version=coord["version"],
                                   conditions=coord["conditions"])
        unbound = [plan("b", id="other", text="Другой стенд", **coord), proof,
                   dict(trial, experiment="other", **coord)]
        for withdrawn in (None, trial["id"], proof["id"]):
            entries = unbound + ([withdraw(withdrawn)] if withdrawn else [])
            yield f"unbound_{coord['version']}_{coord['conditions']}_{withdrawn}", [entries], {}
    yield "withdrawn_fact", [stage, [*same, withdraw("obs-same")]], {}
    yield "complete_old", [old], dict(complete_basis=True)
    yield "complete_stage", [stage], dict(complete_basis=True)


def dependent_history(events, *, alternative=False):
    ledger = Ledger()
    claims = [dict(kind="claim", id=key, text=key, scope="records")
              for key in ("clock", "sync", *HYPOTHESES)]
    claims[1]["requires"] = ["clock"]
    if alternative:
        claims[3]["alternatives"] = ["a"]
    else:
        claims[3]["requires"] = ["sync"]
    ledger.publish(claims + [plan(h) for h in HYPOTHESES], "author", 2)
    for revision, event in enumerate(events, 3):
        ledger.publish(event, "author", revision)
    return ledger.packet(dict(id="past", version=TARGET["version"], workspace="lab",
                              head=sha256(canonical(events).encode()).hexdigest(), revision=2 + len(events)))


def small_histories():
    for hit in (True, False):
        main = measurement("b", "main", hit=hit, source="primary")
        for name, others, metadata in scenarios(hit):
            for index, events in enumerate(permutations([main, *others])):
                past = packet("past", *events)
                past["task"].update(metadata)
                if metadata.get("complete_basis"):
                    for fact in past["evidence"]:
                        fact["measured"] = {"version": fact["version"]}
                yield f"{name}/hit={hit}/{index}", past
        stage = measurement("b", "stage", hit=not hit, conditions="stage")[:1]
        clock = measurement("clock", "time")[0]
        sync = measurement("sync", "sync")[0]
        counter = measurement("clock", "late", hit=False, project_version=OLD)[0]
        for name, basis in (
            ("valid_chain", [clock, sync]),
            ("split_chain", [dict(clock, project_version=OLD), dict(clock, id="stage", conditions="stage"), sync]),
            ("contested_chain", [clock, counter, sync]),
            ("alternative", measurement("a", "alternative")[:1]),
        ):
            for index, events in enumerate(permutations([main, stage, basis])):
                yield f"{name}/hit={hit}/{index}", dependent_history(events, alternative=name == "alternative")


def comparisons():
    current = packet(designs=[plan("a", cost=1), plan("b"), plan("c")])
    for name, past in small_histories():
        expected = pairwise_reference(past)
        result = choose(current, past)
        rows = {r["attempt"]: (r["used"], r["reason"], r.get("vote")) for r in result["observations"]
                if r["experiment"] == "read-b"}
        score = next(((r["hits"], r["sources"], r["estimate"]) for r in result["ranked"]
                      if r["id"] == "read-b"), None)
        yield name, expected, (rows, result["recommended"], result["reason"], score)


class HistoricalEvidence(unittest.TestCase):
    def test_pairwise_reference(self):
        for name, expected, actual in comparisons():
            with self.subTest(case=name):
                self.assertEqual(expected, actual)

    def test_only_mapped_history_is_relaxed_not_local_or_global_state(self):
        for hit in (True, False):
            main = measurement("b", "main", hit=hit)
            other = measurement("b", "other", hit=not hit, conditions="stage")[:1]
            past = packet("past", main, other)
            before = canonical(past)
            claim = next(c for c in past["claims"] if c["id"] == "b")
            self.assertEqual((claim["state"], claim["support_sources"], claim["counter_sources"]),
                             ("contested", 1, 1))
            local = recommend(past, **TARGET, objective="note_rank")
            self.assertEqual((local["recommended"], local["reason"]), (None, "review_attempt_source"))
            self.assertEqual(choose(packet("now", main, other))["reason"], CONFLICT)
            incomplete = policy("past")
            incomplete["bindings"] = [b for b in incomplete["bindings"] if b["task_id"] != "past"
                                      or b["experiment"] != "read-b"]
            unbound = choose(packet(), past, policy=incomplete)
            self.assertFalse(any(row["used"] for row in unbound["observations"]))
            self.assertTrue(choose(packet(), past)["observations"][0]["used"])
            self.assertEqual(before, canonical(past))

    def test_foreign_counterexample_cannot_repair_the_incoming_measurement(self):
        for hit in (True, False):
            main = measurement("b", "main", hit=hit)
            other = measurement("b", "other", hit=not hit, conditions="stage")[:1]
            for group, change, reason in (
                ("evidence", dict(binding_conflict=True), "needs_revalidation"),
                ("evidence", dict(watch_issue="unavailable"), "needs_revalidation"),
                ("evidence", dict(project_version=OLD), "version_different"),
                ("evidence", dict(source="different"), "evidence_mismatch"),
                ("attempts", dict(watch_issue="unavailable"), "needs_revalidation"),
            ):
                with self.subTest(hit=hit, group=group, change=change):
                    past = packet("past", main, other)
                    past[group][0].update(change)
                    row, = choose(packet(), past)["observations"]
                    self.assertEqual((row["used"], row["reason"]), (False, reason))
            past = packet("past", main, other)
            past["profile_issue"] = "delivery_profile_changed"
            self.assertEqual(choose(packet(), past)["observations"][0]["reason"], "profile_issue")
            unavailable = packet("past", main, other)
            unavailable["task"]["complete_basis"] = True
            self.assertEqual(choose(packet(), unavailable)["observations"][0]["reason"], "basis_unconfirmed")
            unknown = packet("past", main, other)
            del unknown["evidence"][0]["version"]
            self.assertEqual(choose(packet(), unknown)["observations"][0]["reason"], "source_identity_unknown")
            changed = dict(kind="verification", target="obs-main", verdict="checked", version="instrument:2",
                           conditions=TARGET["conditions"], reason="Смена прибора")
            stale = packet("past", main, other, [changed])
            self.assertEqual(choose(packet(), stale)["observations"][0]["reason"], "needs_revalidation")

    def test_foreign_counterexample_cannot_override_outcome_validation(self):
        for proof, reason in ((dict(claim="a"), "stance_mismatch"),
                              (dict(claim="a", stance="contradicts"), "ambiguous_evidence")):
            with self.subTest(reason=reason):
                main = measurement("b", "main", **proof)
                other = measurement("a", "other", hit=reason == "ambiguous_evidence", conditions="stage")[:1]
                result = choose(packet(), packet("past", main, other))
                row, = result["observations"]
                self.assertEqual((row["used"], row["reason"]), (False, reason))

    def test_source_and_observation_conflicts_survive_the_slice(self):
        main = measurement("b", "main", source="shared")
        other = measurement("b", "stage", hit=False, conditions="stage")[:1]
        clean = packet("past", main, other)
        contrary = packet("other", measurement("b", "miss", hit=False, source="shared"))
        for donors in permutations([clean, contrary]):
            result = choose(packet(), *donors)
            self.assertEqual((result["recommended"], result["reason"]), (None, "source_conflict"))
            self.assertEqual([r["reason"] for r in result["observations"]], ["source_conflict"] * 2)
        different = measurement("b", "second", hit=False, claim="a", stance="supports")
        result = choose(packet(), packet("past", main, different, other))
        self.assertEqual([r["reason"] for r in result["observations"]], ["conflicting_observations"] * 2)
        self.assertFalse(any(r["used"] for r in result["observations"]))
        self.assertEqual(result["recommended"], "read-a")
