"""Состояние одной ветви. Нет I/O, полей судьи, номера случая и календаря."""

from collections import deque


BASELINES = ("ALWAYS", "LAST", "LOCAL_LAST", "NEVER", "PAUSE1", "PAUSE2", "SMOOTH", "WINDOW")
ARMS = BASELINES + ("LINK", "NO_GROUP", "SQL")
LINK = ("source", "target", "invert", "version", "revision", "condition")


def identity(step):
    return tuple(step[k] for k in LINK)


def donor(step):
    return step["source"], step["group"], step["version"], step["condition"]


class Policy:
    def __init__(self, arm, paid):
        if arm not in ARMS:
            raise ValueError(arm)
        self.arm = "LINK" if arm == "SQL" else arm
        self.channels = {} if arm in ("NEVER", "LOCAL_LAST") else {
            donor(h): h["channel"] for h in paid
        }
        self.local = {}
        self.links = {}
        self.failed = set()
        self.window = deque(maxlen=4)
        self.votes = []

    def collective(self, step, after, direction):
        # Голоса — только согласованные наблюдаемые смены знака. Повторный
        # запрос к тому же источнику второго свидетеля не создаёт.
        groups, near = set(), set()
        for source, group, hit, changed in reversed(self.votes[after:]):
            if hit != direction:
                break
            if changed and source != step["source"]:
                groups.add(group)
                if group == step["group"]:
                    near.add(source)
        if len(groups) >= 2:
            return "global"
        if len(near) >= 2:
            return "group"
        return None

    def estimate(self, step, hits, n, last, streak, after):
        # Вероятность того, что применим заявленный перенос. Только SMOOTH
        # накапливает весь ряд без забывания; 2:1 — умеренно положительный prior.
        name = self.arm
        if name == "ALWAYS":
            return 1, 1, "transfer"
        if name.startswith("PAUSE"):
            return (1, 2, "paused") if len(self.failed) >= int(name[-1]) else (1, 1, "active")
        if name == "SMOOTH":
            return hits + 2, n + 3, "smoothed"
        if name == "WINDOW":
            return sum(self.window) + 2, len(self.window) + 3, "window4"
        if name == "LAST":
            return int(last), 1, "latest"
        if name == "LINK":
            reason = self.collective(step, after, not last)
            if reason:
                return (1 if last else 4), 5, reason
        confidence = (9, 10) if streak <= 1 else (19, 20)
        a, b = confidence
        return (a if last else b - a), b, ("prior" if n == 0 else "link")

    def decide(self, step):
        if not step["allowed"]:
            return None, None, None, "forbidden", 0, 0
        key = identity(step)
        channel = self.channels.get(donor(step))
        hits, n, last, streak, after = self.links.get(key, (0, 0, True, 0, 0))
        if channel is None:
            hint = None
            if self.arm != "NEVER" and key in self.local:
                a, b, reason = 1 - self.local[key], 1, "local"
            else:
                a, b, reason = 1, 2, "cold"
        else:
            hint = channel ^ step["invert"]
            a, b, reason = self.estimate(step, hits, n, last, streak, after)
            if hint == 1:
                a = b - a
        # P(0) = a/b. Первая проба 0 дешевле в ожидании, когда
        # c0 + (1-p0)*c1 <= c1 + p0*c0. При равенстве — меньший канал.
        c0, c1 = step["prices"]
        first = int(c0 * (b - a) > c1 * a)
        return first, hint, a / b, reason, hits, n

    def observe(self, step, evidence):
        if evidence is None:
            return "no-proof"
        if not step["allowed"] or type(evidence) is not int or evidence not in (0, 1):
            raise ValueError("unapproved measurement")
        key = identity(step)
        self.local[key] = evidence
        channel = self.channels.get(donor(step))
        if channel is None:
            return "local"
        hits, n, last, streak, _ = self.links.get(key, (0, 0, True, 0, 0))
        hit = (channel ^ step["invert"]) == evidence
        if self.arm == "LINK":
            self.votes.append((step["source"], step["group"], hit, hit != last))
        self.links[key] = hits + hit, n + 1, hit, (streak + 1 if last == hit else 1), len(self.votes)
        self.window.append(hit)
        if not hit:
            self.failed.add(step["source"])
        return ("confirm" if last else "recover") if hit else ("break" if last else "reject")
