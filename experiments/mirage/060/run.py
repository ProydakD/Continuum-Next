import gc
import json
from weakref import WeakKeyDictionary


class Draft:
    name = "rules.py"

    def review(self):
        return self.name


def measure(table, callback):
    drafts = [Draft() for _ in range(4)]
    drafts[1].link = drafts[1]
    alias = drafts[2]
    for i, draft in enumerate(drafts):
        table[draft] = (i, draft.review if callback and i == 3 else None)
    del draft, drafts
    gc.collect()
    retained = sorted(i for i, _ in table.values())
    live_hit = table.get(alias, (None,))[0] == 2
    del alias
    gc.collect()
    return {"while_open": retained, "live_hit": live_hit,
            "after_close": sorted(i for i, _ in table.values())}


print(json.dumps({table.__name__: [measure(table(), callback) for callback in (False, True)]
                  for table in (dict, WeakKeyDictionary)}))
