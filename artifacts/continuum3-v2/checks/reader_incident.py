"""Причины, неразличимые в старом журнале. Изолированные ответы, без сети и без ключей."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from experiments.continuum3_v2 import budget, reader, reader_access as access, reader_transport, score
from experiments.continuum3_v2.protocol import digest, encode, fingerprint, generate, load, save

if not __debug__:
    raise RuntimeError("run without -O")


def reproduce():
    plan, slots = access.original()
    live = access.FOLDER / "live"
    start, booking, row = [load(live / name) for name in ("start.json", "slot-00.reserve", "slot-00.json")]
    record = dict(**slots[0], index=0, plan=access.ORIGINAL, previous=digest(start), mode="live")
    assert booking == dict(index=0, request=digest(record), input_tokens=16384, output_tokens=900,
                           seconds=75, started=booking["started"])
    assert start["start"] <= booking["started"] <= start["start"] + reader.WALL - 75
    outcome = row["result"]
    observed = {k: v for k, v in outcome.items() if k != "ns"}
    assert observed == dict(error="unsafe_or_unknown_response")
    packet = json.loads(record["request"]["input"])
    assessment = score.assess(generate(plan["worlds"][0]), packet["question"], packet["history"], None)
    payload = dict(**record, result=outcome, assessment=assessment, skip=observed["error"])
    assert row == dict(**payload, checksum=digest([booking, payload]))
    try:
        reader.execute(access.FOLDER, "audit", live=True)
    except ValueError as error:
        assert str(error) == "stopped after failed slot; do not retry"
    else:
        raise AssertionError("failed slot escaped the stop rule")

    answer = reader._measure(slots[0], False)["answer"]
    good = dict(status="completed", model=budget.MODEL, usage=dict(input_tokens=1024, output_tokens=120),
                output=[dict(type="message", content=[dict(type="output_text", text=encode(answer))])])

    def ok(obj):
        return httpx.Response(200, json=obj)

    cases = {f"http_{n}": httpx.Response(n, json={"error": {"message": "fixture-only"}})
             for n in (400, 401, 403, 429, 500)}
    cases["connect"] = httpx.ConnectError("fixture-only")
    cases["model"] = ok(dict(good, model="other"))
    cases["usage"] = ok(dict(good, usage={}))
    cases["output"] = ok(dict(good, output=[]))
    cases["success"] = ok(good)

    def fake_worker(worker, body):
        assert body == record["request"]
        with patch("sys.stdin", io.StringIO(encode(body))), redirect_stdout(io.StringIO()) as stdout:
            worker()
        assert "fixture-only" not in stdout.getvalue()
        return json.loads(stdout.getvalue())

    same, diagnostics = [], {}
    for case, response in cases.items():
        with patch.object(httpx, "post", side_effect=[response, response]) as stub, \
                patch.object(reader, "_send", side_effect=lambda body: fake_worker(reader._worker, body)):
            result = reader._measure(slots[0], True)
            result.pop("ns")
            current = fake_worker(reader_transport._worker, slots[0]["request"])
            assert stub.call_count == 2
            assert stub.call_args_list[0] == stub.call_args_list[1]
        if result == observed:
            same.append(case)
        if case in ("success", "output"):
            assert result["input_tokens"] == 1024 and result["output_tokens"] == 120
        if case == "success":
            assert result["answer"] == current["answer"] == answer
        diagnostics[case] = {k: v for k, v in current.items() if k not in ("answer", "model")}
    assert same == ["http_400", "http_401", "http_403", "http_429", "http_500", "connect", "model", "usage"]
    assert digest(fingerprint(live.iterdir())) == access.CLOSED
    return dict(plan=digest(plan), closed=access.CLOSED, slot=0, usage=None, observed=outcome,
                offline_cases=len(cases), api_calls_by_this_check=0,
                indistinguishable_when_time_ignored=same, new_diagnostics=diagnostics)


if __name__ == "__main__":
    with patch.dict("os.environ", {"OPENAI_API_KEY": "fixture-only"}), \
            patch("socket.socket.connect", side_effect=AssertionError("network")), \
            patch("subprocess.run", side_effect=AssertionError("child")):
        report = reproduce()
    dest = Path(__file__).with_suffix(".json")
    if sys.argv[1:] == ["--write"]:
        save(dest, report)
    assert report == load(dest)
    print("Indistinguishable in slot 00:", report["indistinguishable_when_time_ignored"])
