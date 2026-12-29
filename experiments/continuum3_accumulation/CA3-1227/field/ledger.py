"""Закрытый журнал первой попытки, Python 3.12. Не запускает сессии и не является судьёй."""

from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sqlite3

K = (10, 25, 50, 100, 200)
ARMS = {"A", "B", "C", "D"}
STRATA = {"reuse", "revised", "unrelated", "novel"}
MODEL = "gpt-6.3-astra"
EMPTY_BYTES = b"empty-v1"
EMPTY = hashlib.sha256(EMPTY_BYTES).hexdigest()
STATES = ("planned", "issued", "response_saved", "judged", "sealed")
COUNTERS = ("input_tokens", "cached_input", "output_tokens", "cost_microusd", "memory_microusd",
            "repeat_errors", "reinvestigations", "stale")
INPUTS = ("task", "snapshot", "judge")
PLAN_FIELDS = {"id", "project", "step", "slot", "stratum", "arm", "role", "parent",
               "wave", "position", "freeze", *INPUTS}
PRIMARY = ("stage", "plan", "issue", "before", "physical_before", "response", "after",
           "physical_after", "judgment", "metering")


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _norm(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _digest(obj):
    return _sha(_norm(obj).encode("utf-8"))


def _integer(value):
    return type(value) is int and value >= 0


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _hash(value):
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{64}", value))


def _blob(source):
    if isinstance(source, bytes):
        return source
    _check(isinstance(source, Path) and not source.is_symlink() and not source.is_junction(),
           "snapshot must be bytes or a local path without links")
    if source.is_file():
        return source.read_bytes()
    _check(source.is_dir(), "profile not found")
    # Только остановленный и изолированный профиль. Не пропускаем скрытые файлы, WAL или индексы.
    items, folders = [], [source]
    while folders:
        for path in folders.pop().iterdir():
            _check(not path.is_symlink() and not path.is_junction(), "link in profile")
            name = path.relative_to(source).as_posix()
            if path.is_dir():
                folders.append(path)
                items.append([name, "dir"])
            else:
                _check(path.is_file(), "not a regular file")
                with path.open("rb") as stream:
                    items.append([name, path.stat().st_size, hashlib.file_digest(stream, "sha256").hexdigest()])
    return _norm(sorted(items)).encode("utf-8") if items else EMPTY_BYTES


def check_inputs(plan_row, *, task, snapshot, judge):
    """Сверка с реальными байтами или файлами в доверенной области, без помещения ключей в журнал."""
    actual = {k: _sha(_blob(v)) for k, v in zip(INPUTS, (task, snapshot, judge), strict=True)}
    _check(all(plan_row[k] == actual[k] for k in INPUTS), "changed primary input bytes")
    return actual


def _validate_plan(plan, stage):
    """Проверяем переданную последовательность; недостающие назначения никогда не порождаем."""
    _check(stage in ("synthetic", "dev", "field"), "invalid stage")
    _check(isinstance(plan, list) and (plan or stage == "dev"), "expected plan list")
    families = defaultdict(list)
    tasks, ids, freezes = set(), set(), set()
    for p in plan:
        _check(type(p) is dict and p.keys() == PLAN_FIELDS, "plan schema")
        _check(all(_hash(p[k]) for k in (*INPUTS, "freeze", "id")), "plan hashes")
        _check(p["id"] == _digest({k: v for k, v in p.items() if k != "id"}) and p["id"] not in ids,
               "changed or duplicate plan id")
        ids.add(p["id"])
        freezes.add(p["freeze"])
        project = p["project"]
        _check(_text(project) and re.fullmatch("[a-z0-9_-]{1,48}", project) and
               project.startswith("sim-") == (stage == "synthetic"), "project or stage")
        _check(all(_integer(p[k]) for k in ("step", "slot", "wave", "position")) and
               1 <= p["step"] <= 200 and 0 <= p["slot"] <= 8 and p["wave"] > 0 and
               p["position"] > 0 and p["stratum"] in STRATA, "plan coordinates")
        families[project].append(p)
    _check(len(freezes) <= 1 and (stage != "field" or len(families) >= 3), "freeze or family count")

    for rows in families.values():
        previous, positions, seen_arms = {}, {}, defaultdict(set)
        snapshots, main, strata = {}, set(), defaultdict(Counter)
        last = None
        for p in rows:
            t, slot, wave, arm = (p[k] for k in ("step", "slot", "wave", "arm"))
            k = next((end for end in K[1:] if end - 9 <= t <= end), None)
            roles = ARMS | ({"D0", "D10"} if slot else {"D10"} if k else set())
            _check((not slot or t in K) and arm in roles and arm not in seen_arms[wave] and
                   positions.get(wave, 0) < p["position"] <= len(roles), "arm, slot or position")
            seen_arms[wave].add(arm)
            positions[wave] = p["position"]
            _check(p["role"] == ("probe" if slot else "rebuild" if arm == "D10" else "main"), "role")
            if stage != "dev":
                _check(wave == t + 8 * sum(end < t for end in K) + slot, "wrong wave")
            if last and last["wave"] == wave:
                _check(all(last[key] == p[key] for key in (*INPUTS, "step", "slot", "stratum")),
                       "different inputs within wave")
            else:
                _check(not last or (last["wave"] < wave and (last["step"], last["slot"]) < (t, slot)),
                       "nonchronological plan")
                _check(p["task"] not in tasks, "repeated task")
                tasks.add(p["task"])
                state = t if slot else t - 1
                _check(snapshots.setdefault(state, p["snapshot"]) == p["snapshot"], "wrong S(k)")
                if slot:
                    strata[t][p["stratum"]] += 1
                else:
                    _check(p["snapshot"] not in main, "reused main state")
                    main.add(p["snapshot"])
            last = p
            # Новая ветвь на каждом интервале восстановления. В первой точке D10 — копия D.
            source = "D" if slot and t == 10 and arm == "D10" else arm
            branch = (source, k if source == "D10" else None)
            _check(p["parent"] == previous.get(branch), "foreign, stale or missing parent")
            if not slot and arm != "A":
                previous[branch] = p["id"]
        _check(snapshots.get(200) not in main, "final probe before task 200")
        if stage != "dev":
            _check(len(rows) == 1080 and all(strata[t] == Counter({s: 2 for s in STRATA}) for t in K),
                   "incomplete schedule or probe balance")
    return families


def _primary(record):
    return {k: record[k] for k in PRIMARY}


def _result(record):
    p, issue, judgment, meter = (record[k] for k in ("plan", "issue", "judgment", "metering"))
    ended = meter.get("ended_ms")
    _check(_integer(ended) and ended > issue["started_ms"], "bad end time")
    confirmed = meter.get("confirmed")
    _check(confirmed is None or (confirmed is True and record["stage"] != "synthetic"), "model conflict")
    evidence = (issue, record["response"], meter)
    if confirmed:
        _check(all(any(packet.get(k) for packet in evidence) for k in
                   ("observed_model", "observed_effort", "configuration_evidence")), "missing model evidence")
    counts = {k: meter.get(k) for k in COUNTERS}
    reason = meter.get("missing_reason")
    _check(reason is None or _text(reason), "bad missing_reason")
    _check(all(v is None or _integer(v) for v in counts.values()), "invalid counter")
    _check(None not in counts.values() or reason, "unexplained missing counter")
    for part, total in (("cached_input", "input_tokens"), ("memory_microusd", "cost_microusd")):
        _check(counts[part] is None or counts[total] is not None and counts[part] <= counts[total],
               "invalid subcount")
    if judgment["status"] == "lost":
        incident = record["response"]["lost_receipt"]
        _check(all(v is None for v in counts.values()) and confirmed is None and
               incident == {"ended_ms": ended, "reason": reason}, "loss must preserve unknowns")
    return dict(id=p["id"], stage=record["stage"], **{k: p[k] for k in INPUTS},
                model=MODEL, effort="xhigh", confirmed=confirmed, session=issue["session"],
                started_ms=issue["started_ms"], ended_ms=ended, before=record["before"],
                after=record["after"], missing_reason=reason, receipt=_digest(_primary(record)),
                **{k: judgment[k] for k in ("status", "success", "critical")}, **counts)


class _Timeline:
    """Индексы в памяти полностью выводятся из событий. Один проход при открытии или аудите."""

    def __init__(self, plan, families, stage):
        self.records = {p["id"]: dict.fromkeys((*PRIMARY, "result")) |
                        dict(stage=stage, plan=p, state="planned") for p in plan}
        self.families = families
        self.next_index = Counter()
        self.latest_end = Counter()
        self.open_count = Counter()
        self.sessions = set()
        self.blobs = set()

    def _issue(self, p, payload):
        issue = payload["issue"]
        _check(all(issue.get(k) == p[k] for k in INPUTS), "changed issue inputs")
        _check(issue.get("model", MODEL) == MODEL and issue.get("effort", "xhigh") == "xhigh",
               "different requested configuration")
        _check(_text(issue.get("session")) and issue["session"] not in self.sessions, "session reused")
        start, project = issue.get("started_ms"), p["project"]
        _check(_integer(start), "bad start time")
        i = self.next_index[project]
        rows = self.families[project]
        _check(rows[i]["id"] == p["id"], "out-of-order issue")
        if i:
            prev = self.records[rows[i - 1]["id"]]
            _check(prev["issue"]["started_ms"] <= start, "start order")
            if prev["plan"]["wave"] != p["wave"]:
                _check(not self.open_count[project] and self.latest_end[project] <= start, "wave barrier")
        parent = self.records.get(p["parent"])
        _check(not parent or parent["state"] == "sealed", "unsealed parent")
        expected = (parent["after"], parent["physical_after"]) if parent else (EMPTY, EMPTY)
        _check((payload["before"], payload["physical_before"]) == expected, "wrong source snapshot")

    def transition(self, old, state, payload):
        """Валидация без побочных эффектов, в том числе перед составной квитанцией потери."""
        _check(state in STATES[1:] and STATES.index(state) == STATES.index(old["state"]) + 1,
               f"forbidden transition {old['state']} -> {state}")
        key = {"issued": "issue", "response_saved": "response", "judged": "judgment", "sealed": "metering"}[state]
        expected = {key}
        if state == "issued":
            expected.update(("before", "physical_before"))
        if state == "response_saved":
            expected.update(("after", "physical_after"))
        _check(type(payload) is dict and payload.keys() == expected and type(payload[key]) is dict,
               "event schema")
        p = old["plan"]
        packet = payload[key]
        _check(packet.get("assignment", p["id"]) == p["id"], "foreign assignment")
        _check(packet.get("stage", old["stage"]) == old["stage"], "different stage")
        if state != "issued":
            session = old["issue"]["session"]
            _check(packet.get("session", session) == session, "foreign session")
        _check(packet.get("observed_model") in (None, MODEL) and packet.get("observed_effort") in (None, "xhigh"),
               "different observed configuration")
        new = old | payload | {"state": state}
        if state == "issued":
            self._issue(p, payload)
        elif state == "response_saved":
            _check(packet, "missing response")
            if p["slot"] or p["arm"] == "A" or "lost_receipt" in packet:
                _check((new["after"], new["physical_after"]) == (old["before"], old["physical_before"]),
                       "write in probe, A or lost attempt")
        elif state == "judged":
            status, ok, critical = (packet.get(k) for k in ("status", "success", "critical"))
            _check(status in ("judged", "refused", "timeout", "infra", "lost", "invalid") and
                   _integer(ok) and _integer(critical) and ok + critical <= 1 and
                   (not ok or status == "judged"), "invalid judgment")
            _check((status == "lost") == ("lost_receipt" in old["response"]), "missing loss receipt")
        else:
            new["result"] = _result(new)
        return new

    def apply(self, record):
        rid, project = record["plan"]["id"], record["plan"]["project"]
        self.records[rid] = record
        if record["state"] == "issued":
            self.sessions.add(record["issue"]["session"])
            self.next_index[project] += 1
            self.open_count[project] += 1
            self.blobs.update((record["before"], record["physical_before"]))
        elif record["state"] == "response_saved":
            self.blobs.update((record["after"], record["physical_after"]))
        elif record["state"] == "sealed":
            self.open_count[project] -= 1
            self.latest_end[project] = max(self.latest_end[project], record["result"]["ended_ms"])


class Ledger:
    """Один диспетчер, несколько параллельных назначений внутри волны. Открывать через with."""

    def __init__(self, db_path: Path, plan: list[dict], stage="dev", *, anchor=None, resume=False):
        self._plan = deepcopy(plan)
        self._stage = stage
        self._families = _validate_plan(self._plan, stage)
        self._plan_sha = _sha("".join(_norm(p) + "\n" for p in plan).encode("utf-8"))
        self._seed = _digest(["runner-v1", stage, self._plan_sha])
        path = Path(db_path)
        exists = path.exists()
        _check(not path.is_symlink() and (exists or not (resume or anchor)), "missing resume database")
        self._db = sqlite3.connect(path, timeout=0.25, isolation_level="IMMEDIATE")
        try:
            self._db.execute("PRAGMA locking_mode=EXCLUSIVE")
            _check(self._db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal", "WAL unavailable")
            self._db.execute("PRAGMA synchronous=FULL")
            self._db.execute("BEGIN EXCLUSIVE")
            if not exists:
                self._create()
            self._db.commit()
            self.verify(anchor)
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self._db.close()

    def _create(self):
        db = self._db
        db.execute("CREATE TABLE snapshots (sha TEXT PRIMARY KEY, content BLOB NOT NULL) STRICT")
        db.execute("CREATE TABLE events (seq INTEGER PRIMARY KEY, id TEXT, state TEXT, body TEXT,"
                   " previous TEXT, sha TEXT, UNIQUE(id,state)) STRICT")
        db.execute("CREATE TABLE tip (singleton INTEGER PRIMARY KEY CHECK(singleton=1), "
                   "seed TEXT, seq INTEGER, sha TEXT) STRICT")
        self._seq, self._head = 0, self._seed
        for p in self._plan:
            self._insert(p["id"], "planned", _norm(p))
        db.execute("INSERT INTO tip VALUES(1,?,?,?)", (self._seed, self._seq, self._head))

    def _insert(self, rid, state, body):
        seq = self._seq + 1
        sha = _digest([seq, rid, state, body, self._head])
        self._db.execute("INSERT INTO events VALUES(?,?,?,?,?,?)", (seq, rid, state, body, self._head, sha))
        self._seq, self._head = seq, sha

    def _commit(self, rid, events, blobs=()):
        previous = self._view.records[rid]
        prepared = []
        for state, payload in events:
            body = _norm(payload)
            previous = self._view.transition(previous, state, json.loads(body))
            prepared.append((state, body, previous))
        try:
            with self._db:
                for sha, content in dict(blobs).items():
                    if sha not in self._view.blobs:
                        self._db.execute("INSERT INTO snapshots VALUES(?,?)", (sha, content))
                for state, body, _ in prepared:
                    self._insert(rid, state, body)
                self._db.execute("UPDATE tip SET seq=?, sha=? WHERE singleton=1", (self._seq, self._head))
            for _, _, record in prepared:
                self._view.apply(record)
        except BaseException:
            # При неизвестном исходе COMMIT не используем старое представление. Требуется восстановление.
            self.close()
            raise

    def issue(self, rid, issue: dict, logical=EMPTY_BYTES, physical=EMPTY_BYTES):
        logical, physical = _blob(logical), _blob(physical)
        before, profile = _sha(logical), _sha(physical)
        self._commit(rid, [("issued", dict(issue=issue, before=before, physical_before=profile))],
                     [(before, logical), (profile, physical)])

    def save(self, rid, response: dict, logical, physical):
        logical, physical = _blob(logical), _blob(physical)
        after, profile = _sha(logical), _sha(physical)
        self._commit(rid, [("response_saved", dict(response=response, after=after, physical_after=profile))],
                     [(after, logical), (profile, physical)])

    def judge(self, rid, judgment: dict):
        self._commit(rid, [("judged", {"judgment": judgment})])

    def seal(self, rid, metering: dict):
        self._commit(rid, [("sealed", {"metering": metering})])
        return deepcopy(self._view.records[rid]["result"])

    def lose(self, rid, ended_ms: int, reason: str):
        old = self._view.records[rid]
        _check(old["state"] == "issued" and _text(reason), "loss requires ambiguous issued attempt")
        incident = dict(ended_ms=ended_ms, reason=reason)
        self._commit(rid, [
            ("response_saved", dict(response={"lost_receipt": incident}, after=old["before"],
                                    physical_after=old["physical_before"])),
            ("judged", {"judgment": dict(status="lost", success=0, critical=0)}),
            ("sealed", {"metering": dict(ended_ms=ended_ms, missing_reason=reason)}),
        ])
        return deepcopy(self._view.records[rid]["result"])

    def state(self, rid):
        return self._view.records[rid]["state"]

    def record(self, rid):
        return deepcopy(self._view.records[rid])

    def primary(self, rid):
        _check(self.state(rid) == "sealed", "not sealed")
        return deepcopy(_primary(self._view.records[rid]))

    def snapshot(self, sha):
        row = self._db.execute("SELECT content FROM snapshots WHERE sha=?", (sha,)).fetchone()
        _check(row and _sha(row[0]) == sha, "missing or corrupt snapshot")
        return row[0]

    def results(self):
        return [deepcopy(r["result"]) for r in self._view.records.values() if r["state"] == "sealed"]

    def verify_results(self, rows):
        """Сверяет внешнюю выгрузку с первичными пакетами, включая неполную серию, без учёта порядка."""
        expected = {r["id"]: r for r in self.results()}
        for row in rows:
            _check(type(row) is dict and row.get("id") in expected, "foreign or duplicate result")
            _check(_norm(row) == _norm(expected.pop(row["id"])), "result differs from primary")
        _check(not expected, "missing sealed result")

    def pending(self):
        return [dict(id=rid, state=r["state"]) for rid, r in self._view.records.items()
                if r["state"] != "sealed"]

    def anchor(self):
        return dict(events=self._seq, head=self._head)

    def verify(self, anchor=None):
        """Сверяет хеш-цепочку и все переходы, при наличии — также независимую метку префикса."""
        db = self._db
        _check(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "SQLite integrity")
        view = _Timeline(self._plan, self._families, self._stage)
        seq, head = 0, self._seed
        if anchor is not None:
            _check(_integer(anchor.get("events")) and _hash(anchor.get("head")), "invalid anchor")
            if not anchor["events"]:
                _check(anchor["head"] == head, "different genesis")
        for index, rid, state, body, prev, sha in db.execute("SELECT * FROM events ORDER BY seq"):
            _check(index == seq + 1 and prev == head and sha == _digest([index, rid, state, body, prev]),
                   "broken event chain")
            seq, head = index, sha
            if anchor and index == anchor["events"]:
                _check(sha == anchor["head"], "changed anchored prefix")
            if index <= len(self._plan):
                p = self._plan[index - 1]
                _check(state == "planned" and rid == p["id"] and body == _norm(p), "changed plan")
            else:
                payload = json.loads(body)
                _check(body == _norm(payload), "noncanonical event")
                view.apply(view.transition(view.records[rid], state, payload))
        _check(seq >= len(self._plan) and (not anchor or seq >= anchor["events"]), "truncated ledger")
        _check(db.execute("SELECT * FROM tip").fetchall() == [(1, self._seed, seq, head)], "broken journal tip")
        stored = set()
        for sha, content in db.execute("SELECT sha, content FROM snapshots"):
            _check(_sha(content) == sha, "corrupt snapshot")
            stored.add(sha)
        _check(stored == view.blobs, "missing or orphan snapshot")
        self._view, self._seq, self._head = view, seq, head
        counts = Counter(r["state"] for r in view.records.values())
        lost = sum(r["state"] == "sealed" and r["result"]["status"] == "lost" for r in view.records.values())
        return dict(stage=self._stage, plan_sha256=self._plan_sha, assignments=len(self._plan), **self.anchor(),
                    states={s: counts[s] for s in STATES}, sealed=counts["sealed"], lost=lost, snapshots=len(stored))
