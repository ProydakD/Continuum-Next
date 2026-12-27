import json
import subprocess


def read(path):
    return subprocess.check_output(["git", "show", "3a726c1:" + path]).decode("utf8")

import re


section = read("artifacts/export-demo.html").split('id="claims">')[1].split('</section>')[0]
cards = re.findall(r'class="status (\w+)">.*?<b>(.*?)</b>', section)
marks = {"stale": "[!]", "needs_revalidation": "[?]", "supported": "[+]"}


def print_test(step):
    length = cuts = misses = 0
    for status, body in cards:
        mark = marks[status]
        line = "".join(mark + body[i:i+step] for i in range(0, len(body), step))
        length += len(line)
        for start in range(len(line)):
            for end in range(start + 20, len(line) + 1):
                cut = line[start:end]
                if len(re.sub(r"[\[\]!?+]", "", cut)) >= 8:
                    cuts += 1
                    misses += mark not in cut
    return dict(chars=length, cuts=cuts, undecidable=misses)


print(json.dumps({"once": print_test(1000), "every_12": print_test(12),
                  "cards": [s for s, _ in cards]}))
