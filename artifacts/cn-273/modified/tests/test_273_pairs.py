"""Независимый попарный эталон для маленьких историй с неполной картой."""
from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations, permutations, product
import unittest

from continuum_next.ledger import Ledger, canonical
from continuum_next.planning import recommend
from test_273_history import CONFLICT, TARGET, fact, plan, reading


@dataclass(frozen=True)
class Sample:
    key: str
    method: str | None
    signature: str
    hypotheses: str
    excluded: str


def pairwise(samples):
    """Все замеры здесь пригодны, источники различны, посторонние факты вне цели."""
    disputed = set()
    for left, right in combinations(samples, 2):
        if set(left.hypotheses) != set(right.hypotheses) or left.excluded == right.excluded:
            continue
        if left.method and right.method:
            same = left.method == right.method
        else:
            same = left.signature == right.signature
        if same:
            disputed.update([left.key, right.key])

    observations = {}
    votes = []
    for item in samples:
        vote = None
        if item.key in disputed:
            reason = CONFLICT
        elif item.method != "main":
            reason = "unbound_method"
        else:
            reason = "counted"
            vote = "hit" if item.excluded == "a" else "miss"
            votes.append(vote)
        observations["try." + item.key] = (vote is not None, reason, vote)
    hits, sources = votes.count("hit"), len(votes)
    winner = "scan.b" if 2 * hits > sources else "scan.a"
    return observations, (hits, sources, f"{hits+1}/{sources+2}"), winner


def packet(task, plans, entries=(), *, requirements=None):
    ledger = Ledger()
    claims = [dict(kind="claim", id=h, text=h, scope="service", **(requirements or {}).get(h, {}))
              for h in ("clock", "sync", "c", "a", "b")]
    ledger.publish(claims + plans, "tester", 2)
    if entries:
        ledger.publish(entries, "tester", 3)
    head = sha256(canonical([claims, plans, entries]).encode()).hexdigest()
    return ledger.packet(dict(workspace="lab", id=task, version="v2", head=head, revision=3 if entries else 2))


def current():
    return packet("now", [plan("scan.a", "A", 1), plan("scan.b", "B")])


def link(task, key, method, yes="yes", no="no"):
    return dict(task_id=task, experiment=key, method=method, hit=[yes], miss=[no])


def ask(now, past, bindings):
    policy = dict(workspace="lab", task_id="now", scope="service", bindings=bindings, **TARGET)
    return recommend(now, history=[past], objective="note_rank", policy=policy, compare_history=True, **TARGET)


def compare(now, samples, stance, *, orders=None):
    designs, groups = [], []
    links = [link("now", "scan.b", "main")]
    for item in samples:
        # У каждого плана собственный словарь исходов и порядок гипотез.
        design = plan(item.key, item.signature)
        design["hypotheses"] = list(item.hypotheses)
        yes, no = "yes." + item.key, "no." + item.key
        design["outcomes"] = [dict(id=yes, excludes=["a"]), dict(id=no, excludes=["b"])]
        designs.append(design)
        if item.method:
            links.append(link("past", item.key, item.method, yes, no))
        surviving = "b" if item.excluded == "a" else "a"
        claim = surviving if stance == "supports" else item.excluded
        group = reading(item.key, claim, yes if item.excluded == "a" else no, stance)
        group[1]["hypotheses"] = design["hypotheses"][::-1]
        groups.append(group)
    opposite = "contradicts" if stance == "supports" else "supports"
    foreign = [fact("stage", "a", opposite, conditions="stage"), fact("old", "a", opposite, project_version="v1")]
    if orders:
        plans, facts, mapping = orders
        designs = [designs[i] for i in plans]
        groups = [groups[i] for i in facts]
        links = [links[i] for i in mapping]
        foreign.reverse()
    entries = [foreign[0], *(entry for group in groups for entry in group), foreign[1]]
    expected = pairwise(samples)
    result = ask(now, packet("past", designs, entries), links)
    rows = {r["attempt"]: (r["used"], r["reason"], r.get("vote")) for r in result["observations"]}
    score = next(r for r in result["ranked"] if r["id"] == "scan.b")
    return expected, (rows, (score["hits"], score["sources"], score["estimate"]), result["recommended"])


def comparisons():
    now = current()
    methods = (None, "main", "other")
    variants = list(product(methods, ("scan", "other scan"), ("ab", "abc"), "ab"))
    for stance, side, second, third in product(("supports", "contradicts"), "ab", variants, variants):
        samples = (Sample("first", "main", "scan", "ab", side),
                   Sample("second", *second), Sample("third", *third))
        yield (stance, side, second, third), *compare(now, samples, stance)
    # Связь между двумя явными методами только через третью строку.
    # Спор middle/right не должен помешать голосу left.
    bridge = (Sample("left", "main", "renamed", "ab", "a"),
              Sample("middle", None, "renamed", "ba", "a"),
              Sample("right", "other", "renamed", "ab", "b"))
    for orders in product(permutations(range(3)), repeat=3):
        yield ("bridge", *orders), *compare(now, bridge, "contradicts", orders=orders)


class PartialMapPairs(unittest.TestCase):
    def test_all_pairs(self):
        count = failures = 0
        first = None
        for name, expected, actual in comparisons():
            count += 1
            if expected != actual:
                failures += 1
                first = first or (name, expected, actual)
        self.assertEqual(count, 2 * 2 * 24**2 + 6**3)
        self.assertEqual(failures, 0, f"{failures}/{count}; first (case, expected, actual): {first}")


class AliasBoundaries(unittest.TestCase):
    def setUp(self):
        self.now = current()
        self.plans = [plan(key, "scan") for key in ("first", "alias", "twin")]
        self.links = [link("now", "scan.b", "main"), link("past", "first", "main")]
        self.first = reading("first", "b", "yes")
        self.alias = reading("alias", "a", "no")
        self.foreign = fact("extra", "a", "contradicts", conditions="stage")

    def check_alias(self, extra, reason, **options):
        past = packet("past", self.plans, [*self.first, *self.alias, self.foreign, *extra], **options)
        answer = ask(self.now, past, self.links)
        counted = reason != CONFLICT
        self.assertEqual([(r["used"], r["reason"]) for r in answer["observations"]],
                         [(counted, "counted" if counted else CONFLICT), (False, reason)])
        self.assertEqual(answer["recommended"], "scan.b" if counted else "scan.a")

    def test_bad_premise_still_invalidates_alias(self):
        chain = dict(sync=dict(requires=["clock"]), a=dict(requires=["sync"]))
        valid = [fact("tick", "clock", "supports"), fact("signal", "sync", "supports")]
        self.check_alias(valid, CONFLICT, requirements=chain)
        for contrary in (fact("off", "clock", "contradicts", project_version="v1"),
                         fact("off", "clock", "contradicts", conditions="stage")):
            self.check_alias([*valid, contrary], "needs_revalidation", requirements=chain)
        self.check_alias([fact("alt", "c", "supports")], "conflicting_evidence",
                         requirements=dict(a=dict(alternatives=["c"])))

    def test_unknown_or_local_fact_beats_separate_foreign_one(self):
        missing = fact("other", "a", "contradicts", project_version="v1")
        del missing["conditions"]
        for contrary in (missing, fact("other", "a", "contradicts"),
                         fact("other", "a", "contradicts", project_version="git:unresolved")):
            self.check_alias([contrary], "conflicting_evidence")
        check = dict(kind="verification", target="other", verdict="checked", version=missing["version"],
                     conditions="bench", reason="rechecked")
        self.check_alias([missing, check], CONFLICT)
        self.check_alias([dict(missing, project_version="v2"), check], "conflicting_evidence")

    def test_withdrawal_or_invalid_measurement_removes_only_the_dispute(self):
        for target, reason in (("try.alias", "attempt_withdrawn"), ("proof.alias", "evidence_withdrawn"),
                               ("alias", "experiment_withdrawn"), ("extra", CONFLICT)):
            self.check_alias([dict(kind="withdraw", target=target, reason="retire")], reason)
        check = dict(kind="verification", target="proof.alias", verdict="unavailable",
                     conditions="bench", reason="offline")
        self.check_alias([check], "needs_revalidation")
        self.alias[1]["outcome"] = "yes"  # Исключает a, а факт подтверждает a.
        self.check_alias([], "stance_mismatch")

    def test_attempt_withdrawal_does_not_remove_local_fact(self):
        contrary = reading("alias", "b", "no", "contradicts")
        entries = [*self.first, *contrary, dict(kind="withdraw", target="try.alias", reason="retire")]
        before = ask(self.now, packet("past", self.plans, entries), self.links)
        self.assertEqual((before["recommended"], before["reason"]), (None, "conflicting_evidence"))
        entries.append(dict(kind="withdraw", target="proof.alias", reason="retire"))
        after = ask(self.now, packet("past", self.plans, entries), self.links)
        self.assertEqual((after["recommended"], after["reason"]), ("scan.b", "ranked"))

    def test_repeated_source_and_source_conflict_have_distinct_priority(self):
        links = [*self.links, link("past", "twin", "main")]
        for claim, outcome in (("a", "no"), ("b", "yes")):
            twin = reading("twin", claim, outcome)
            for entry in twin:
                entry.update(source=self.first[0]["source"])
            shared = [*self.first, *twin, self.foreign]
            plain = ask(self.now, packet("past", self.plans, shared), links)
            mixed = ask(self.now, packet("past", self.plans, shared + self.alias), links)
            if claim == "a":
                self.assertEqual((mixed["reason"], mixed["recommended"]), ("source_conflict", None))
                reasons = ["source_conflict", "source_conflict"]
                self.assertEqual([r["reason"] for r in mixed["observations"]], reasons + [CONFLICT])
            else:
                self.assertEqual((plain["recommended"], plain["ranked"][0]["sources"]), ("scan.b", 1))
                reasons = ["duplicate_source", "counted"]
                self.assertEqual([r["reason"] for r in mixed["observations"]], [CONFLICT] * 3)
            self.assertEqual([r["reason"] for r in plain["observations"]], reasons)
