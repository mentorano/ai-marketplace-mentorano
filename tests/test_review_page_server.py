#!/usr/bin/env python3
"""Tests for serve.py of the owner review page (utils:review-page): it keeps the owner's
comments in comments.jsonl. The server runs on a free 127.0.0.1 port in a thread, in a temp
folder; no network beyond 127.0.0.1. Fixtures: test_review_page.py.

Run:  python3 tests/test_review_page_server.py
"""
from __future__ import annotations

import http.client
import json
import re
import subprocess
import sys
import threading
import unittest
from pathlib import Path

from test_review_page import PNG, SCRIPTS, Folder, build, comments, serve


class ServerTest(Folder):
    def setUp(self):
        super().setUp()
        build.build(self.dir)
        self.server = serve.make_server(self.dir, port=0, quiet=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        super().tearDown()

    def request(self, method: str, path: str, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        payload = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode("utf-8")
        conn.request(method, path, body=payload, headers={"Content-Type": "application/json", **(headers or {})})
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response.status, data

    def post(self, body, headers=None):
        status, data = self.request("POST", "/comments", body, headers)
        return status, json.loads(data.decode("utf-8"))

    def test_post_then_get_round_trip_persists_to_comments_jsonl(self):
        status, row = self.post({"id": "LH1", "verdict": "change", "text": "  a larger button\n"})
        self.assertEqual(status, 200, row)
        self.assertEqual((row["id"], row["verdict"], row["text"]), ("LH1", "change", "a larger button"))
        self.assertRegex(row["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        self.assertEqual(self.post({"id": "LH2", "verdict": "ok"})[0], 200)
        status, data = self.request("GET", "/comments")
        self.assertEqual(status, 200)
        rows = json.loads(data.decode("utf-8"))
        self.assertEqual([(r["id"], r["verdict"]) for r in rows], [("LH1", "change"), ("LH2", "ok")])
        self.assertEqual(set(rows[0]), {"ts", "id", "verdict", "text"})
        lines = (self.dir / "comments.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0]), rows[0])

    def test_a_comment_id_is_stored_and_returned(self):
        status, row = self.post({"id": "LH1", "verdict": "ok", "comment_id": "c0ffee00-1234"})
        self.assertEqual((status, row.get("comment_id")), (200, "c0ffee00-1234"), row)
        stored = json.loads((self.dir / "comments.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(stored["comment_id"], "c0ffee00-1234")
        rows = json.loads(self.request("GET", "/comments")[1].decode("utf-8"))
        self.assertEqual(rows[0]["comment_id"], "c0ffee00-1234")

    def test_a_bad_comment_id_is_refused_and_not_written(self):
        for bad in (None, 5, "", "short", "a" * 65, "has space 1", "../../etc/x"):
            with self.subTest(bad=bad):
                self.assertEqual(self.post({"id": "LH1", "verdict": "ok", "comment_id": bad})[0], 400)
        self.assertFalse((self.dir / "comments.jsonl").exists())

    def test_an_old_record_without_a_comment_id_is_still_read(self):
        (self.dir / "comments.jsonl").write_text(json.dumps(
            {"ts": "t0", "id": "LH2", "verdict": "ok", "text": ""}, ensure_ascii=False) + "\n", encoding="utf-8")
        self.assertEqual(self.post({"id": "LH1", "verdict": "ok", "comment_id": "c0ffee00-5678"})[0], 200)
        rows = json.loads(self.request("GET", "/comments")[1].decode("utf-8"))
        self.assertEqual(rows[0], {"ts": "t0", "id": "LH2", "verdict": "ok", "text": ""})
        self.assertEqual(rows[1]["comment_id"], "c0ffee00-5678")

    def test_the_page_and_its_screenshots_are_served(self):
        status, data = self.request("GET", "/index.html")
        self.assertEqual(status, 200)
        self.assertIn("LH1".encode("utf-8"), data)
        status, data = self.request("GET", "/LH1/dialog%20390x844.png")
        self.assertEqual((status, data), (200, PNG))

    def test_bad_comments_are_refused_and_not_written(self):
        for body in ({"id": "LH9", "verdict": "ok"}, {"id": "LH1", "verdict": "yes"},
                     {"id": "LH1", "verdict": "ok", "text": 5}, ["LH1", "ok"], {"verdict": "ok"}):
            with self.subTest(body=body):
                self.assertEqual(self.post(body)[0], 400)
        self.assertEqual(self.request("POST", "/comments", b"{not json")[0], 400)
        self.assertEqual(self.request("POST", "/elsewhere", {"id": "LH1", "verdict": "ok"})[0], 404)
        self.assertFalse((self.dir / "comments.jsonl").exists())

    def test_a_review_page_refuses_accept_verdicts_and_an_empty_text_where_one_is_needed(self):
        for body in ({"id": "LH1", "verdict": "Works"}, {"id": "LH1", "verdict": "Problem", "text": "x"},
                     {"id": "LH1", "verdict": "change"}, {"id": "LH1", "verdict": "question", "text": "  \n"}):
            with self.subTest(body=body):
                self.assertEqual(self.post(body)[0], 400)
        self.assertFalse((self.dir / "comments.jsonl").exists())
        self.assertEqual(self.post({"id": "LH1", "verdict": "question", "text": "why?"})[0], 200)

    def test_an_accept_page_takes_only_its_own_verdicts(self):
        self.write_accept()  # read at every POST: no restart
        for body in ({"id": "PR1", "verdict": "ok"}, {"id": "PR1", "verdict": "change", "text": "x"},
                     {"id": "PR1", "verdict": "Problem"}, {"id": "PR1", "verdict": "Problem", "text": " "},
                     {"id": "PR1", "verdict": "question"}, {"id": "LH1", "verdict": "Works"}):
            with self.subTest(body=body):
                status, row = self.post(body)
                self.assertEqual(status, 400, row)
        self.assertFalse((self.dir / "comments.jsonl").exists())
        status, row = self.post({"id": "PR1", "verdict": "Works"})
        self.assertEqual(status, 200, row)
        self.assertEqual((row["verdict"], row["text"]), ("Works", ""))
        self.assertEqual(self.post({"id": "PR2", "verdict": "Problem", "text": "wrong date"})[0], 200)
        self.assertEqual(self.post({"id": "PR2", "verdict": "question", "text": "which time zone?"})[0], 200)
        self.assertEqual(len((self.dir / "comments.jsonl").read_text(encoding="utf-8").splitlines()), 3)

    def test_a_post_after_a_cut_last_line_is_kept_and_read(self):  # full r1 F5
        cut = '{"ts": "t0", "id": "LH2", "verdict": "question", "text": "'.encode("utf-8") + "é".encode("utf-8")[:1]
        (self.dir / "comments.jsonl").write_bytes(cut)
        self.assertEqual(self.post({"id": "LH1", "verdict": "ok"})[0], 200)
        status, data = self.request("GET", "/comments")
        self.assertEqual(status, 200)
        self.assertEqual([(r["id"], r["verdict"]) for r in json.loads(data.decode("utf-8"))], [("LH1", "ok")])
        out = comments.report(self.dir)
        self.assertTrue(out.startswith("Lines: 2\n"), out)
        self.assertIn("- L2 [new]", out)

    def test_a_text_over_the_limit_is_refused_not_cut(self):  # full r1 F6
        status, row = self.post({"id": "LH1", "verdict": "change", "text": "é" * (serve.MAX_TEXT + 1)})
        self.assertEqual(status, 413, row)
        self.assertFalse((self.dir / "comments.jsonl").exists())
        self.assertEqual(self.post({"id": "LH1", "verdict": "change", "text": "é" * serve.MAX_TEXT})[0], 200)

    def test_foreign_origin_or_host_is_refused(self):
        good = {"id": "LH1", "verdict": "ok"}
        self.assertEqual(self.post(good, {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.post(good, {"Host": "evil.example"})[0], 403)
        self.assertEqual(self.request("GET", "/comments", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.post(good, {"Origin": f"http://localhost:{self.port}"})[0], 200)
        self.assertEqual(self.post(good, {"Origin": f"http://127.0.0.1:{self.port}"})[0], 200)

    def test_nothing_outside_the_folder_is_served(self):
        (Path(self.tmp.name) / "secret.txt").write_text("no", encoding="utf-8")
        status, _ = self.request("GET", "/../secret.txt")
        self.assertEqual(status, 404)

    def test_a_symlink_out_of_the_folder_is_not_followed(self):  # r1 F4
        secret = Path(self.tmp.name) / "secret.txt"
        secret.write_text("no", encoding="utf-8")
        (self.dir / "link.txt").symlink_to(secret)
        status, data = self.request("GET", "/link.txt")
        self.assertEqual(status, 404)
        self.assertNotEqual(data, b"no")


class LanServerTest(Folder):
    """--lan: the owner's phone on the same network. Bound to 127.0.0.1 here (no firewall prompt
    in a test); `local_clients` emptied, so the test client counts as a phone on the LAN."""
    LAN = "192.0.2.10"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        super().tearDown()

    def setUp(self):
        super().setUp()
        build.build(self.dir)
        self.server = serve.make_server(self.dir, port=0, quiet=True, lan_ip=self.LAN, bind="127.0.0.1")
        self.server.local_clients = set()
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.lan = {"Host": f"{self.LAN}:{self.port}"}

    def raw(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        payload = None if body is None else json.dumps(body).encode("utf-8")
        conn.request(method, path, body=payload, headers={"Content-Type": "application/json", **(headers or {})})
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response, data

    def test_a_lan_client_without_the_key_is_refused(self):
        self.assertEqual(self.raw("GET", "/index.html", headers=self.lan)[0].status, 403)
        self.assertEqual(self.raw("GET", "/index.html?k=wrong", headers=self.lan)[0].status, 403)
        self.assertEqual(self.raw("GET", "/index.html?k=%D0%AF", headers=self.lan)[0].status, 403)
        self.assertEqual(self.raw("GET", "/index.html", headers={**self.lan, "Cookie": f"{serve.COOKIE}_{self.port}=x"})[0].status, 403)
        # the right key under another server's cookie name opens nothing here
        other = {**self.lan, "Cookie": f"{serve.COOKIE}_{self.port + 1}={self.server.token}"}
        self.assertEqual(self.raw("GET", "/index.html", headers=other)[0].status, 403)
        self.assertEqual(self.raw("POST", "/comments", {"id": "LH1", "verdict": "ok"}, self.lan)[0].status, 403)
        self.assertFalse((self.dir / "comments.jsonl").exists())

    def test_the_key_in_the_link_opens_the_page_and_its_cookie_the_rest(self):
        response, _ = self.raw("GET", f"/index.html?k={self.server.token}", headers=self.lan)
        self.assertEqual(response.status, 200)
        cookie = response.getheader("Set-Cookie", "")
        self.assertIn(f"{serve.COOKIE}_{self.port}={self.server.token}", cookie)  # one name per port
        self.assertIn("HttpOnly", cookie)
        jar = {**self.lan, "Cookie": cookie.split(";")[0]}
        self.assertEqual(self.raw("GET", "/LH1/dialog%20390x844.png", headers=jar)[0].status, 200)
        posted = self.raw("POST", "/comments", {"id": "LH1", "verdict": "ok"},
                          {**jar, "Origin": f"http://{self.LAN}:{self.port}"})
        self.assertEqual(posted[0].status, 200, posted[1])
        self.assertEqual(self.raw("GET", "/comments", headers=jar)[0].status, 200)

    def test_the_lan_url_carries_the_key(self):
        self.assertEqual(serve.lan_url(self.server), f"http://{self.LAN}:{self.port}/index.html?k={self.server.token}")

    def test_find_lan_ip_falls_back_to_the_host_name_without_a_route(self):  # full r2 F1
        from unittest import mock

        class NoRoute:
            def __init__(self, *args):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def connect(self, address):
                raise OSError("Network is unreachable")

        hosts = [(2, 2, 17, "", ("127.0.0.1", 0)), (2, 2, 17, "", ("192.168.1.20", 0))]
        with mock.patch.object(serve.socket, "socket", NoRoute), \
                mock.patch.object(serve.socket, "getaddrinfo", return_value=hosts):
            self.assertEqual(serve.find_lan_ip(), "192.168.1.20")
        with mock.patch.object(serve.socket, "socket", NoRoute), \
                mock.patch.object(serve.socket, "getaddrinfo", side_effect=OSError("no name")):
            self.assertIsNone(serve.find_lan_ip())

    def test_the_lan_host_is_refused_without_lan(self):
        plain = serve.make_server(self.dir, port=0, quiet=True)
        thread = threading.Thread(target=plain.serve_forever, daemon=True)
        thread.start()
        try:
            self.assertIsNone(serve.lan_url(plain))
            port = plain.server_address[1]
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/index.html", headers={"Host": f"{self.LAN}:{port}"})
            self.assertEqual(conn.getresponse().status, 403)
            conn.close()
        finally:
            plain.shutdown()
            plain.server_close()
            thread.join(timeout=5)

class ServeCliTest(Folder):
    def test_cli_binds_a_free_local_port_and_writes_server_json(self):
        proc = subprocess.Popen([sys.executable, str(SCRIPTS / "serve.py"), str(self.dir)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            line = proc.stdout.readline().strip()
            match = re.match(r"^READY http://127\.0\.0\.1:(\d+)/index\.html$", line)
            self.assertTrue(match, line)
            info = json.loads((self.dir / "server.json").read_text(encoding="utf-8"))
            self.assertEqual(info["port"], int(match.group(1)))
            self.assertEqual(info["pid"], proc.pid)
        finally:
            proc.terminate()
            proc.communicate(timeout=10)

if __name__ == "__main__":
    unittest.main()
