"""Static cross-check of test records; only asks bare Git for object data."""
from io import BytesIO
import re
import subprocess

from openings import LAB, OWN, digest


def git(*args, request=None):
    command = ["git", "-c", "core.hooksPath=NUL", "-c", "gc.auto=0",
               "--git-dir=" + str(LAB / "private/corpus/git/r02.git"), *args]
    env = {"SystemRoot": r"C:\Windows", "PATH": r"C:\Windows\System32;C:\Program Files\Git\cmd",
           "HOME": str(OWN), "GIT_CONFIG_GLOBAL": "NUL", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_NO_REPLACE_OBJECTS": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(command, env=env, input=request, cwd=OWN, check=True, capture_output=True).stdout


def contents(pairs):
    ordered = sorted(set(pairs))
    for rev, path in ordered:
        if not re.fullmatch(r"[a-f0-9]{40}", rev) or ".." in path or not re.fullmatch(
                r"tests/[\w./+-]+\.snap|src/language-css/parser-postcss\.js", path):
            raise ValueError("Unexpected object")
    request = "".join(f"{r}:{p}\n" for r, p in ordered).encode()
    records = BytesIO(git("cat-file", "--batch", request=request))
    result = {}
    for pair in ordered:
        header = records.readline().split()
        if len(header) != 3 or header[1] != b"blob":
            raise ValueError(f"Missing test object: {pair}")
        raw = records.read(int(header[2]))
        if len(raw) != int(header[2]) or records.read(1) != b"\n":
            raise ValueError("Partial blob")
        result[pair] = header[0].decode(), raw.decode("utf-8")
    if records.read():
        raise ValueError("Unexpected trailing bytes")
    return result


# A bounded reader for the two historical Jest table formats. Never evaluate text.
ENTRY = re.compile(r"^exports\[\x60((?:\\.|[^\x60\\])+)\x60\] = \x60\n(.*?)\n\x60;$", re.M | re.S)


def entries(blob):
    for entry in ENTRY.finditer(blob):
        key, body = entry.groups()
        text = re.sub(r"\\([\\$\x60])", r"\1", body)
        if re.match(r"^=+options=+\n", text):
            split = re.split(r"\n=+output=+\n", text)
            if len(split) != 2:
                continue
            context, result = split
            inp = re.split(r"\n=+input=+\n", context)[-1]
            output = result.rsplit("\n", 1)[0]
        else:
            if text[:1] == text[-1:] == '"':
                text = re.sub(r'\\([\\"])', r'\1', text[1:-1])
            parts = re.split(r"~{15,}\n", text)
            if len(parts) < 2:
                continue
            inp, output = parts[0], parts[-1]
        yield key, digest(body.encode()), inp, output


# Restricted follow-up only for the 18 gaps. No global fuzzy matching or replacement.
MIGRATIONS = {
    90: ["css_scss"],
    96: ["comments"],
    98: ["flow_function_parentheses"],
    119: ["typescript_decorators"],
    124: ["flow_generic"],
    129: ["typescript_decorators"],
    130: ["flow_function_parentheses"],
    148: ["js/test-declarations"],
    153: ["jsx/ignore"],
    158: ["js/multiparser-css"],
    164: ["js/multiparser-html"],
    165: ["flow-repo/symbol"],
    178: ["format/flow/intersection"],
    183: ["format/js/export-extension"],
    190: ["format/js/comments-closure-typecast"],
    196: ["format/js/comments"],
    197: ["format/typescript/union"],
    198: ["format/scss/scss"],
}


def snapshot(name):
    return "tests/" + name + "/__snapshots__/jsfmt.spec.js.snap"


def lines(output, first, last):
    return "".join(output.splitlines(keepends=True)[first-1:last])


# Closed set of manually audited differences. No general equivalence via AST or regex.
# (start line, end line, interpretation). All other candidates require exact span bytes.
DIVERGENCES = {
    90: (214, 214, "spacing"),
    96: (2, 4, "spacing"),
    119: (49, 51, "reversed"),
    124: (1, 6, "semicolon-wrap"),
    129: (49, 51, "reversed"),
    130: (40, 42, "spacing"),
    148: (64, 68, "comma"),
    178: (35, 39, "comma"),
    183: (10, 13, "comma"),
    196: (60, 63, "binding"),
    197: (39, 42, "binding"),
    198: (301, 301, "spacing"),
}


def compact(text):
    return re.sub(r"[ \t\r\n]+", "", text)


def accepted_difference(kind, old, sample):
    if not sample or old == sample:
        return False
    if kind == "spacing":
        return compact(old) == compact(sample)
    if kind == "comma":
        return any(ch == "," and sample[:j] + sample[j+1:] == old for j, ch in enumerate(sample))
    if kind == "semicolon-wrap":
        return sample.count(";") == 2 and compact(sample.replace(";", "")) == compact(old)
    if kind == "binding":
        key = r"^(function|const) \w+"
        return bool(re.match(key, old) and re.match(key, sample) and
                    re.sub(key, r"\1", old) == re.sub(key, r"\1", sample))
    if kind == "reversed":
        before = old.splitlines()
        after = sample.splitlines()
        return (len(before) == 2 and len(after) == 3 and before[0].lstrip().startswith("@")
                and after[0].startswith(before[0] + " components: ") and after[0].endswith("<")
                and after[2].strip() == ">;" and compact(sample) == compact(old))
    raise ValueError(kind)


def locate(archive, rev, step, expected, previous):
    for name in MIGRATIONS[step]:
        path = snapshot(name)
        oid, raw = archive[rev, path]
        for key, pin, inp, text in entries(raw):
            same_input = inp == previous["input"]
            if step in DIVERGENCES:
                first, last, kind = DIVERGENCES[step]
                sample = lines(text, first, last)
                if not accepted_difference(kind, expected, sample):
                    continue
                if kind == "reversed":
                    opt = previous["options"]
                    if (not same_input or not key.startswith(opt["filepath"] + " ")
                            or opt["parser"] != "typescript" or opt["printWidth"] != 80
                            or not any(m[1] == key and digest(m[2].encode()) == pin and
                                       'parsers: ["typescript"]\nprintWidth: 80\n' in m[2].split("input=")[0]
                                       for m in ENTRY.finditer(raw))):
                        raise ValueError("Reversal not bound to the same test")
            else:
                kind = "literal"
                parts = text.splitlines(keepends=True)
                n = len(expected.splitlines())
                index = next((i for i in range(len(parts)) if "".join(parts[i:i+n]) == expected), None)
                if index is None:
                    continue
                first, last = index+1, index+n
                sample = expected
            return dict(path=path, blob=oid, key=digest(key.encode()), entry=pin,
                        first=first, last=last, sample=digest(sample.encode()),
                        same_input=same_input, comparison=kind)
    raise ValueError(f"No reviewed match for step {step}")


def checked_entry(archive, rev, record, required_key=None):
    oid, blob = archive[rev, record["path"]]
    if oid != record["blob"]:
        raise ValueError("Test blob mismatch")
    for key, pin, _, text in entries(blob):
        if required_key is not None and required_key != key:
            continue
        if pin == record["entry_sha256"] and ("key_sha256" not in record or
                                               digest(key.encode()) == record["key_sha256"]):
            return key, text
    raise ValueError("Entry binding failed")


def audit_links(meaning, edges, spans, selected):
    pairs = []
    for step, row in meaning.items():
        pairs.append((edges[step]["next_rev"], row["source_git"]["path"]))
        if not row["ancestor"]:
            continue
        for side, field, slot in (("pre_rev", "before", "pre"), ("next_rev", "after", "post")):
            rev = edges[step][side]
            if row["exact_before_after"]:
                pairs.append((rev, row[field]["path"]))
            elif spans[step]["preserved"]:
                pairs.append((rev, spans[step][slot]["path"]))
            else:
                pairs.extend((rev, snapshot(p)) for p in MIGRATIONS[step])
    archive = contents(pairs)
    links = []
    for step, row in meaning.items():
        old = row["ancestor"]
        main = selected[step]
        key, out = checked_entry(archive, edges[step]["next_rev"], row["source_git"], main["key"])
        if key != main["key"] or out != main["output"]:
            raise ValueError("Witness missing from original historical record")
        if not old:
            continue
        if not (old < step and row["ancestor_id"] == meaning[old]["id"]
                and row["lag"] == step-old and row["ancestor_witness"] == meaning[old]["witness"]["fingerprint"]
                and row["first_parent_gap"] == edges[step]["history_index"][0]-edges[old]["history_index"][0]):
            raise ValueError("Invalid ancestral edge")
        result = dict(step=step, ancestor=old, stratum=row["stratum"])
        previous = selected[old]
        for side, field, slot in (("pre_rev", "before", "pre"), ("next_rev", "after", "post")):
            rev = edges[step][side]
            if row["exact_before_after"]:
                key, candidate = checked_entry(archive, rev, row[field], previous["key"])
                if key != previous["key"] or candidate != previous["output"]:
                    raise ValueError("Reported full output not found")
                result["comparison"] = "output"
            else:
                span = spans[step]
                expected = lines(previous["output"], span["first"], span["last"])
                if span["ancestor"] != old or span["sha256"] != digest(expected.encode()):
                    raise ValueError("Historical span mismatch")
                if span["preserved"]:
                    pos = span[slot]
                    _, candidate = checked_entry(archive, rev, pos)
                    if lines(candidate, pos["first"], pos["last"]) != expected:
                        raise ValueError("Reported fragment mismatch")
                    result["comparison"] = "span"
                else:
                    found = locate(archive, rev, step, expected, previous)
                    result[slot] = found
                    result["comparison"] = found["comparison"]
        if "pre" in result and result["pre"]["sample"] != result["post"]["sample"]:
            raise ValueError("Follow-up differs on opposing sides")
        links.append(result)
    return links


def breakpoint(edges, selected):
    # Bound the disappearance to a test change, not a proven runtime change.
    prior = selected[36]
    path = prior["snapshot_path"]
    revisions = [edges[112]["next_rev"], *edges[112]["bridge_first_parent"]]
    data = contents([(rev, path) for rev in revisions])
    changes = []
    for offset, rev in enumerate(revisions):
        oid, raw = data[rev, path]
        if changes and changes[-1]["blob"] == oid:
            continue
        fields = [out for _, _, inp, out in entries(raw) if inp == prior["input"]]
        if len(fields) != 1:
            raise ValueError("Cannot locate earlier input")
        old = lines(prior["output"], 50, 51)
        same = old in fields[0]
        if not same and not accepted_difference("reversed", old, lines(fields[0], 49, 51)):
            raise ValueError("Unreviewed transition")
        changes.append(dict(offset=offset, rev=rev, blob=oid, retained=same))
    return changes
