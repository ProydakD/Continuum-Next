"""S: негативные пробы в памяти; не обращается к API или очереди на диске."""
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
import json
import sys

from recount import CAP, W, read, sha

sys.path.insert(0,str(Path.cwd()))
from experiments.continuum3_v4 import pilot_forms, pilot_queue, pilot_score


def leak_test(panel):
    stimulus = panel[0][0]
    pilot_forms.validate_public(stimulus)
    catches = []
    for field in ("hint", "id", "position"):
        trial = deepcopy(stimulus)
        if field == "hint":
            trial["task"]["preferred_id"] = trial["task"]["probes"][0]["id"]
        elif field == "id":
            trial["mirrors"][0][0]["id"] = "e9999"
        else:
            trial["mirrors"][0].reverse()
        try:
            pilot_forms.validate_public(trial)
        except ValueError:
            catches.append(field)
    assert len(catches) == 3
    return catches


def queue_test(panel):
    # events — гипотетически закрытые резервы, не ответы участников.
    path = W/"ao1"/"pilot"
    plan = read(path/"plan.json")
    controls = read(path/"controls.json")
    events = []
    for i,slot in enumerate(plan["slots"]):
        events.append({"previous":"test", "slot_id":slot["slot_id"], "sha256":slot["sha256"],
                       "type":"RESERVE", "input_cap":slot["input_cap"], "limits":CAP})
        receipt = dict(response_id=f"synthetic-only-{i}", model=plan["config"]["model"],
                       effort="xhigh", status="incomplete", output_text=None,
                       input_tokens=300, output_tokens=4096, cached_tokens=0, reasoning_tokens=4096)
        events.append(dict(slot_id=slot["slot_id"], type="RECEIPT", receipt=receipt, elapsed_ns=1))
    # Изолируем только чтение носителя. Очерёдность, статусы и оценка — реальный код pre1.
    with patch.object(pilot_queue, "_history", return_value=("test",events)), \
         patch.object(pilot_score, "verify", return_value=(plan,controls,{})):
        score = pilot_score.score(None,panel)
    with patch.object(pilot_queue, "_history", return_value=("test",events[:1])):
        pending, _ = pilot_queue._resume(None,plan)
    assert pending["state"]=="UNKNOWN" and pending["unknown_charge"]
    assert score["model_series_complete"] and score["primary"]["complete"]==0
    return dict(synthetic_only=True, incomplete_count=len(events)//2, queue=score["status"]["state"],
                complete_flag=score["model_series_complete"], missing_bounds=score["primary"]["bounds_missing"],
                delta_returned=score["primary"]["difference"], complete_pairs=score["primary"]["complete"],
                reserve_interrupted=pending["state"])


if __name__=="__main__":
    worlds=[(read(W/"ao1"/"inputs"/"II"/f"{i}.json"),read(W/"private"/"ao1"/"II"/f"{i}.json"))
            for i in range(26)]
    print(json.dumps(dict(script=sha(Path(__file__).read_bytes()),leaks_caught=leak_test(worlds),
                          incomplete=queue_test(worlds)),indent=2))
