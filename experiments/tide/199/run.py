import json
from importlib import import_module

lab = import_module("experiments.tide.191.run")

from html.parser import HTMLParser
from continuum_next.report import render_report


class Summary(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_summary = self.reading = False
        self.lines = []

    def handle_starttag(self, tag, attrs):
        if tag == "div" and dict(attrs).get("class") == "summary":
            self.in_summary = True
        if self.in_summary and tag == "li":
            self.lines.append("")
            self.reading = True

    def handle_endtag(self, tag):
        if tag == "li":
            self.reading = False
        if tag == "div":
            self.in_summary = False

    def handle_data(self, text):
        if self.reading:
            self.lines[-1] += text


def subtitles(p):
    parser = Summary()
    parser.feed(render_report(p))
    parser.close()
    if len(parser.lines) != len(p["task"]["conclusions"]):
        raise ValueError("Разметка сводки изменилась")
    return "\n".join(parser.lines)


if __name__ == "__main__":
    snapshots = import_module("experiments.tide.198.run").snapshots
    rows = []
    for p in [*snapshots(), *lab.history()[-1:-3:-1]]:
        text = subtitles(p)
        rows.append(dict(text=text, chars=len(text),
                         intact=all(lab.claims(p)[k]["text"] in text for k in p["task"]["conclusions"]),
                         warning=("Не применять" in text) == ("Не применять" in lab.report(p))))
    print(json.dumps(dict(rows=rows), ensure_ascii=False))
