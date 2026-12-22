#!/usr/bin/env python3
"""Write one agent's comment on a review page, through the page's server.

Usage: say.py <review folder> <section ID> <verdict> --as tester|session [--text TEXT | --text -]

verdict: testing, passes, fixed, note, fails, skipped; the last four need a text.
`--text -` reads the text from standard input. The page shows the comment within a few seconds,
marked with its author; it never counts as the owner's answer.
Exit 0: written (prints SAID <ID> <verdict>). Exit 1: no server, or it refused the comment.
Exit 2: bad arguments. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from review_common import AGENTS, SERVER

TIMEOUT = 10


class NotSaid(Exception):
    """The comment was not written; the message says why."""


def post(port: int, comment: dict) -> None:
    request = urllib.request.Request(f"http://127.0.0.1:{port}/comments", method="POST",
                                     data=json.dumps(comment, ensure_ascii=False).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
    # no proxy: the server is on this machine
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=TIMEOUT) as answer:
        answer.read()


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("id")
    parser.add_argument("verdict")
    parser.add_argument("--as", dest="author", choices=AGENTS, required=True)
    parser.add_argument("--text", default="")
    return parser.parse_args(argv)


def server_port(folder: Path) -> int:
    server = folder / SERVER
    try:
        return int(json.loads(server.read_text(encoding="utf-8"))["port"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise NotSaid(f"{server}: no running page server ({error})") from error


def say(args: argparse.Namespace) -> None:
    text = sys.stdin.read() if args.text == "-" else args.text
    port = server_port(args.folder)
    try:
        post(port, {"id": args.id, "verdict": args.verdict, "text": text, "author": args.author,
                    "folder": str(args.folder.resolve()), "comment_id": str(uuid.uuid4())})
    except urllib.error.HTTPError as error:
        raise NotSaid(f"refused ({error.code}): {error.read().decode('utf-8', 'replace')}") from error
    except OSError as error:
        raise NotSaid(f"the page server on port {port} does not answer: {error}") from error


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    try:
        say(args)
    except NotSaid as error:
        print(error, file=sys.stderr)
        return 1
    print(f"SAID {args.id} {args.verdict}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
