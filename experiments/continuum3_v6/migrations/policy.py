"""Чистая политика одной ветви. Нет генератора, судьи, будущих шагов и имён сценариев."""

from functools import lru_cache
from math import comb
from random import Random

from experiments.continuum3_v5.applicability.policy import Policy as LinkPolicy


BASELINES = ("LAST", "SWITCH2", "LINK", "WINDOW", "SMOOTH", "MIX")
ARMS = BASELINES + ("MIGRATE", "NO_GLOBAL", "NO_LOCAL", "NO_SIGNAL", "NO_PRICE",
                     "EMPTY", "SHUFFLED", "INSTANT", "SQL")
PRIORS = {"global": .7, "partial": .5, "none": .3}


def projection(arm, links, signal):
    if arm == "EMPTY":
        return [{k: v for k, v in link.items() if k != "old"} for link in links], None
    if arm == "SHUFFLED":
        old = [link["old"] for link in links]
        Random(60133).shuffle(old)
        links = [dict(link, old=value) for link, value in zip(links, old, strict=True)]
    return links, None if arm == "NO_SIGNAL" else signal


def first_channel(p0, costs):
    c0, c1 = costs
    return int(c0 * (1 - p0) > c1 * p0)


@lru_cache(maxsize=8192)
def population(n, observed, moved, prior):
    """Равные веса внутри двух открытых семейств; подвыборка без возвращения."""
    weights = []
    left = n - observed
    for mass, totals in [(False, (1, 2, n // 4)), (True, (n // 2, n * 3 // 4, n * 7 // 8))]:
        for total in totals:
            if 0 <= total - moved <= left:
                likelihood = comb(left, total - moved) / comb(n, total)
                weights.append((likelihood * (prior if mass else 1 - prior), mass, total))
    evidence = sum(w for w, _, _ in weights)
    if not evidence:
        # Вне открытой сетки (ноль, полный сдвиг, волны): не экстраполируем нулевые веса.
        q = (moved + 1) / (observed + 2)
        return q, q
    global_p = sum(w for w, mass, _ in weights if mass) / evidence
    q = (sum(w * (total - moved) for w, _, total in weights) / (evidence * left)
         if left else moved / n)
    return global_p, max(0., min(1., q))


def link_input(link, step=None):
    """Адаптация к исходной реализации LINK, не размываем область старого измерения."""
    fields = dict(source=link["source"], group=link["contract"], version=link["version"],
                  condition=(link["condition"], link["env"], link["id"]))
    if step is None:
        return dict(fields, channel=link["old"])
    return dict(fields, target=link["field"], revision=link["version"], invert=0,
                allowed=step["allowed"], prices=step["costs"])


class Policy:
    def __init__(self, arm, links, signal):
        if arm not in ARMS:
            raise ValueError(arm)
        self.arm = "MIGRATE" if arm in ("SQL", "SHUFFLED") else arm
        self.links = {link["id"]: link for link in links}
        self.prior = .5 if signal is None else PRIORS[signal]
        self.local = {}
        self.measured = set()
        if arm == "LINK":
            self.link = LinkPolicy("LINK", [link_input(v) for v in links])

    def distribution(self, key):
        # Один действующий голос на связь. NO_LOCAL не использует и косвенный голос этой связи.
        votes = {k: v ^ self.links[k]["old"] for k, v in self.local.items()
                 if k != key or self.arm != "NO_LOCAL"}
        total, moved = len(votes), sum(votes.values())
        group = [v for k, v in votes.items()
                 if self.links[k]["contract"] == self.links[key]["contract"] and k != key]
        if self.arm == "NO_GLOBAL":
            mass, q = None, .5
        else:
            mass, q = population(len(self.links), total, moved, self.prior)
        # Общий прогноз имеет массу восьми псевдонаблюдений на контракт.
        q_group = (8 * q + sum(group)) / (8 + len(group))
        if self.arm == "LAST":
            q_group = 0.
        elif self.arm == "SWITCH2":
            q_group = float(moved >= 2)
        elif self.arm == "WINDOW":
            q_group = (1 + sum(group[-4:])) / (2 + len(group[-4:]))
        elif self.arm == "SMOOTH":
            q_group = (moved + 1) / (total + 2)
        elif self.arm == "MIX":
            # Независимая биномиальная смесь, без знания числа исключений.
            a = self.prior * .75**moved * .25**(total - moved)
            b = (1 - self.prior) * .125**moved * .875**(total - moved)
            mass = a / (a + b)
            q_group = .125 + .625 * mass
        elif self.arm == "INSTANT":
            q_group = next(reversed(votes.values()), 0)
        return q_group, mass, total, len(group)

    def choose(self, step):
        if not step["allowed"]:
            return dict(first=None, p0=None, reason="forbidden")
        if self.arm == "EMPTY":
            return dict(first=first_channel(.5, step["costs"]), p0=.5, reason="cold")
        key = step["link"]
        link = self.links[key]
        if self.arm == "LINK":
            first, _, p, reason, _, _ = self.link.decide(link_input(link, step))
            return dict(first=first, p0=p, reason=reason)
        q, mass, n, group_n = self.distribution(key)
        local = key in self.local and self.arm != "NO_LOCAL"
        if local:
            p0 = float(1 - self.local[key])
        else:
            p0 = q if link["old"] else 1 - q
        prices = (1, 1) if self.arm == "NO_PRICE" else step["costs"]
        forecast = dict(first=first_channel(p0, prices), p0=p0,
                        reason="local" if local else self.arm)
        if self.arm in ("MIGRATE", "NO_LOCAL", "NO_PRICE", "NO_SIGNAL", "NO_GLOBAL", "MIX"):
            forecast.update(mass=mass, q=q, n=n, price_flip=forecast["first"] != first_channel(p0, (1, 1)))
            if self.arm != "MIX":
                forecast["group_n"] = group_n
                if not local:
                    if group_n:
                        forecast["reason"] = "contract"
                    else:
                        forecast["reason"] = "population" if n and mass is not None else "prior"
        return forecast

    def observe(self, step, channel):
        if channel is None or self.arm == "EMPTY":
            return
        if not step["allowed"] or type(channel) is not int or channel not in (0, 1):
            raise ValueError("unapproved measurement")
        if step["object"] in self.measured:
            return
        self.measured.add(step["object"])
        key = step["link"]
        self.local.pop(key, None)
        self.local[key] = channel
        if self.arm == "LINK":
            self.link.observe(link_input(self.links[key], step), channel)

    def revoke(self, key):
        self.local.pop(key, None)
