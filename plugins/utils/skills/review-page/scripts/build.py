#!/usr/bin/env python3
"""Build the owner review page: <review folder>/sections.json -> <review folder>/index.html.

Usage: build.py <review folder>

sections.json:
  {"title": "Review — <topic>", "intro": "<optional paragraph>", "mode": "<optional: review | accept>",
   "sections": [{"id": "LH1", "title": "<short name>", "task": "<optional, e.g. ZD3>",
                 "text": ["<what changed, paragraph>", ...], "look": "<what to look at>",
                 "steps": ["<optional: what to do to test it, one step each>", ...],
                 "links": [{"href": "http://127.0.0.1:5173/x", "label": "<optional>"}],
                 "notes": ["<a warning, e.g. what no screenshot shows>"],
                 "tested": "<optional: what was tried, where, at which sizes, and the result>",
                 "not_tested": "<optional: what nobody tried>",
                 "shots": [{"src": "LH1/dialog-390x844-dark.png", "caption": "<what and size>"}],
                 "code": "<optional preformatted text, e.g. a small diff>"}]}
Every text is plain text (HTML-escaped). A shot path is relative to the review folder.
mode: "review" (the default) takes the verdicts ok, change, question; "accept" (the owner tests
deployed changes) takes Works, Problem, question, adds a counter and a filter, and allows at most
one shot per section.
Exit 0: built (prints BUILT <index.html> <n> sections). Exit 1: a screenshot is missing (one
MISSING line each, nothing written). Exit 2: bad input.
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
from urllib.parse import quote
from pathlib import Path

from review_common import AGENT_VERDICTS, MODES, NOT_TESTED, SECTIONS, BadInput, as_list, as_seq, load_sections, mode_of

TEMPLATE = Path(__file__).resolve().parent / "page.html"
SAVED = 'Comments are kept locally (comments.jsonl) and the session reads them when you say "done". Click a picture for full size. '
MESSAGE = {
    "review": SAVED + '"ok" here means "looks right", not permission for a merge, a push or any other action.',
    "accept": SAVED + '"Works" here means "tested and it works", not permission for a merge, a push, a deploy or any other action.',
}


def e(text) -> str:
    return html.escape(str(text), quote=True)


def section_html(section: dict) -> str:
    sid = section["id"]
    small = e(section["title"]) + (f" ({e(section['task'])})" if section.get("task") else "")
    out = [f'<section id="{e(sid)}" data-title="{e(section["title"])}">',
           f"<h2>{e(sid)} <small>{small}</small></h2>"]
    out += [f"<p>{e(p)}</p>" for p in as_list(section.get("text"))]
    if section.get("look"):
        out.append(f'<p class="look">Look at: {e(section["look"])}</p>')
    out += steps_html(as_seq(section.get("steps")))
    for link in as_seq(section.get("links")):
        label = link.get("label") or link["href"]
        out.append(f'<p><a href="{e(link["href"])}" target="_blank" rel="noopener">{e(label)}</a></p>')
    out += [f'<div class="warn">{e(n)}</div>' for n in as_list(section.get("notes"))]
    out += tests_html(section)
    out += shots_html(as_seq(section.get("shots")))
    if section.get("code"):
        out.append(f"<pre>{e(section['code'])}</pre>")
    out.append("</section>")
    return "\n".join(out)


def shots_html(shots: list[dict]) -> list[str]:
    if not shots:
        return []
    out = ['<div class="shots">']
    for shot in shots:
        caption = shot.get("caption") or shot["src"]
        out.append(f'<figure><img src="{e(quote(shot["src"]))}" alt="{e(caption)}" loading="lazy">'
                   f"<figcaption>{e(caption)}</figcaption></figure>")
    return out + ["</div>"]


def tests_html(section: dict) -> list[str]:
    """What was tested and what was not, or nothing when the section says neither."""
    parts = [f"<b>{label}:</b> {e(section[key])}" for key, label in (("tested", "Tested"), ("not_tested", "Not tested"))
             if section.get(key)]
    return [f'<div class="tests">{" ".join(parts)}</div>'] if parts else []


def steps_html(steps: list[str]) -> list[str]:
    """The numbered steps of a section, or nothing when it has none."""
    return ['<ol class="steps">' + "".join(f"<li>{e(step)}</li>" for step in steps) + "</ol>"] if steps else []


def tools_html(mode: str) -> str:
    """The counter and the filter of an accept page; a review page has neither."""
    if mode != "accept":
        return ""
    problem = MODES[mode][1][0]
    buttons = "".join(f'<button type="button" data-f="{e(value)}" aria-pressed="{str(not value).lower()}">{e(label)}</button>'
                      for value, label in (("", "All"), (NOT_TESTED, NOT_TESTED), (problem, problem)))
    return (f'<p id="count" aria-live="polite"></p>\n'
            f'<div id="filter" class="btns" role="group" aria-label="Filter">{buttons}</div>')


def render(data: dict) -> str:
    mode = mode_of(data)
    parts = {
        "TITLE": e(data["title"]),
        "MODE": e(mode),
        "VERDICTS": e(json.dumps(MODES[mode], ensure_ascii=False)),
        "AGENT_VERDICTS": e(json.dumps(AGENT_VERDICTS, ensure_ascii=False)),
        "MESSAGE": e(MESSAGE[mode]),
        "TOOLS": tools_html(mode),
        "INTRO": f"<p>{e(data['intro'])}</p>" if data.get("intro") else "",
        "SECTIONS": "\n\n".join(section_html(s) for s in data["sections"]),
    }
    template = TEMPLATE.read_text(encoding="utf-8")
    # one pass, so a placeholder inside the owner's text is never expanded
    return re.sub(r"\{\{(TITLE|MODE|VERDICTS|AGENT_VERDICTS|MESSAGE|TOOLS|INTRO|SECTIONS)\}\}", lambda m: parts[m.group(1)], template)


def missing_shots(folder: Path, data: dict) -> list[str]:
    return [f"MISSING {s['id']} {shot['src']}" for s in data["sections"]
            for shot in as_seq(s.get("shots")) if not (folder / shot["src"]).is_file()]


def write_page(index: Path, page: str) -> None:
    """An open page reloads when the file gets newer: leave the file alone when nothing changed,
    and never let a reload see half of it."""
    before = index.stat().st_mtime if index.is_file() else 0
    if before and index.read_text(encoding="utf-8") == page:
        return
    draft = index.with_name(".index.html.new")
    draft.write_text(page, encoding="utf-8")
    if int(draft.stat().st_mtime) <= int(before):  # HTTP gives the time in whole seconds
        os.utime(draft, (int(before) + 1, int(before) + 1))
    os.replace(draft, index)


def build(folder: Path) -> tuple[int, str]:
    folder = Path(folder).resolve()
    try:
        data = load_sections(folder / SECTIONS)
    except BadInput as error:
        return 2, str(error)
    missing = missing_shots(folder, data)
    if missing:
        return 1, "\n".join(missing)
    index = folder / "index.html"
    write_page(index, render(data))
    return 0, f"BUILT {index} {len(data['sections'])} sections"


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] in ("-h", "--help"):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    code, text = build(Path(argv[0]))
    print(text, file=sys.stdout if code == 0 else sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
