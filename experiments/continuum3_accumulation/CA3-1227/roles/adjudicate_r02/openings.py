"""Static, anonymous projection of opened issue events. No checkout or participants."""
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import build_opener, ProxyHandler, Request

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
PC = LAB / "private/chronology_r02"
OWN = LAB / "private/adjudicate_r02"
FOCUS = (24, 25, 74, 84, 86, 93, 105, 109, 131, 132, 133, 143, 165, 179, 188, 190, 192)
DIRECTION = (25, 109, 132, 165, 188, 190)

# Original *input* lines, chosen from the masked projection. No external identifiers.
INPUTS = {24: (3, 4), 25: (2, 3), 74: (9, 9), 84: (9, 14), 86: (24, 44),
          93: (18, 20), 105: (9, 21), 131: (9, 10), 132: (25, 29),
          133: (9, 27), 143: (11, 15), 165: (9, 11), 179: (15, 15),
          188: (34, 39), 190: (11, 13), 192: (11, 17)}

# A narrow vocabulary. Remove links before tokenizing; no authors, edits, raw body or replies.
WORDS = """
input expected expect output actual current format formatted should want result instead
correct incorrect error original better solution syntax valid invalid problem bug formatting
behavior issue this because or not like does would could seem seems if when then as with that
the is a only in each all and by of it at are was can be these first after before removed
left keep right above below last run options parser default reason example breaks use using
used between new line newline lines break single double separate same own place end inside
one two second other long longer short enough style please propose suggest preserve add
adding removes remove tab spaces space whitespace empty indentation width too narrow
consistent inconsistent exact expectedly difference different missing lost looks allow
always never also where without more under possible previous causes no any both following
comment comments opening closing brace braces parentheses parens comma commas list object
expression statement arrow declaration variable value values group type types simple logical
block function argument arguments method member class name case lowercase upper lower uppercase
symbol string boolean number let var const require declare return export import default extends
if for async set call key keyof flow jsdoc js ts javascript typescript tsx jsx babel babylon
css scss sass markdown md html vue script template setup lang styled components extend attrs
ignore prettier nested quote blockquote emphasis underscore underscores escape escaped decorator
decorators auto accessor accessors chain optional chaining ternary linebreaks semi singleQuote
trailingComma insertPragma twice once time times again satisfies cast link related directive
disable next signature parenthesis parameters simply alignment unexpectedly converts converted
context styles closing fields lowercased capitalized written rendered automatic explicitly map
renamed from trailing none always print operator actually input modified arguments through
gets turned into being to but preferably suggest hint note support tags align treated treat
necessary interaction changing calls expressions printWidth intellisense readonly public static
true false
""".split()


def read_rows(path):
    return [json.loads(row) for row in path.read_bytes().splitlines()]


def encode(data):
    return (json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def source_map():
    ledger = read_rows(PC / "task-ledger.jsonl")
    review = {r["id"]: r["proof"] for r in read_rows(PC / "review.jsonl")}
    return {s: review[ledger[s-1]["id"]] for s in FOCUS}


def query(proofs):
    vocab = ",".join(repr(word.lower()) for word in sorted(set(WORDS)))
    ids = ",".join(str(int(r["number"])) for r in proofs.values())
    slices = ",".join(
        f"number = {int(proofs[s]['number'])}, arraySlice(source_lines,{start},{end-start+1})"
        for s, (start, end) in INPUTS.items()
    )
    return f"""WITH splitByChar('\\n',replaceAll(body,'\\r','')) AS source_lines
        SELECT number, toUnixTimestamp(file_time) AS file_hour,
        toUnixTimestamp(created_at) AS created, toUnixTimestamp(updated_at) AS updated,
        lower(hex(SHA256(body))) AS body_sha256, lower(hex(SHA256(title))) AS title_sha256,
        lower(hex(SHA256(arrayStringConcat(multiIf({slices}, []),'\\n')))) AS input_sha256,
        lower(hex(SHA256(replaceRegexpAll(arrayStringConcat(multiIf({slices}, []),'\\n'),
            '[[:space:]]+','')))) AS compact_sha256,
        extract(body,'--print-width ([0-9]{{1,3}})') AS width,
        length(arrayDistinct(extractAll(body,'default as ([A-Za-z0-9_]+)'))) AS alias_count,
        arrayMap(line -> arrayStringConcat(arrayMap(t -> if(lower(t) IN ({vocab}),t,
          if(match(t,'^[0-9]'), if(match(trimRight(line),'^--(print-width|tab-width) [0-9]{{1,3}}$'),t,'N'),
             if(match(t,'^[A-Za-z]'), replaceRegexpAll(replaceRegexpAll(left(t,90),'[a-z0-9]','x'),'[A-Z]','X'),t))),extractAll(line, '[A-Za-z0-9]+|[ -~]'))),
          splitByChar('\\n',replaceRegexpAll(body, 'https?://[^[:space:]]+',''))) AS lines
        FROM github_events WHERE repo_name='prettier/prettier'
        AND event_type='IssuesEvent' AND action='opened' AND number IN ({ids})
        AND file_time<toDateTime('2025-01-01 00:00:00','UTC')
        ORDER BY number, file_time FORMAT JSONEachRow"""


def closure_query(ids):
    numbers = ",".join(str(int(n)) for n in ids)
    return f"""SELECT number, action, toUnixTimestamp(created_at) AS created,
        toUnixTimestamp(file_time) AS file_hour, merged, merge_commit_sha,
        extractAll(body,'(?i)(?:^|[^a-z])(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|address(?:es|ed)?)[: ]+(?:ticket |issue )?(?:#|https?://github.com/prettier/prettier/issues/)([0-9]+)') AS refs
        FROM github_events WHERE repo_name='prettier/prettier' AND event_type='PullRequestEvent'
        AND action IN ('opened','closed') AND number IN ({numbers})
        AND file_time<toDateTime('2025-01-01 00:00:00','UTC')
        ORDER BY number, created, file_time FORMAT JSONEachRow"""


def download(sql):
    request = Request("https://play.clickhouse.com/?" + urlencode({"user": "play", "query": sql}),
                      headers={"User-Agent": "public-history-research/1.0"})
    with build_opener(ProxyHandler({})).open(request, timeout=90) as response:
        raw = response.read(500001)
    if len(raw) >= 500001:
        raise ValueError("Truncated reply")
    return raw


def fetch():
    proofs = source_map()
    by_number = {r["number"]: s for s, r in proofs.items()}
    sql = query(proofs)
    raw = download(sql)
    entries = {}
    for line in raw.splitlines():
        r = json.loads(line)
        s = by_number[r["number"]]
        ref = proofs[s]
        if s in entries or r["file_hour"] != ref["hour"] or any(
            r[k] != ref[k] for k in ("body_sha256", "title_sha256", "created", "updated")
        ):
            raise ValueError(f"Opening mismatch: {s}")
        entries[s] = r
    if set(entries) != set(FOCUS):
        raise ValueError("Not all openings present")
    return encode({"query": digest(sql.encode()), "response": digest(raw), "entries": entries})


def closure_map():
    cases = read_rows(LAB / "private/corpus/r02/deduplicated.jsonl")
    points = read_rows(LAB / "roles/chronology_r02/coordinates.jsonl")
    return {cases[points[s-1]["position"]-1]["evidence"]["merged_prs"][0]: s for s in FOCUS}


def fetch_closures():
    by_pr = closure_map()
    proofs = source_map()
    sql = closure_query(by_pr)
    raw = download(sql)
    entries = []
    for line in raw.splitlines():
        rec = json.loads(line)
        s = by_pr[rec["number"]]
        rec["step"] = s
        rec["refers"] = str(proofs[s]["number"]) in rec.pop("refs")
        entries.append(rec)
    return encode({"query": digest(sql.encode()), "response": digest(raw), "entries": entries})


def record(target, blob):
    if not target.exists():
        with target.open("xb") as out:
            out.write(blob)
    if blob != target.read_bytes():
        raise ValueError("Online replay changed")
    print("MATCH", target.name, len(json.loads(blob)["entries"]), digest(blob))


def main():
    record(OWN / "openings.json", fetch())
    record(OWN / "closures.json", fetch_closures())


if __name__ == "__main__":
    main()
