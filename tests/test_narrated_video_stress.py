#!/usr/bin/env python3
"""Tests for plugins/narrated-video/shared/scripts/bg_stress.py (the bg-stress client).

No network: the server is tests/narrated_stress_stub.py on 127.0.0.1 with port 0; a missed stub fails fast
(BG_STRESS_URL=http://127.0.0.1:9 and BG_STRESS_CLIENT=<tmp>/none.py by default). The fake stress.py files carry
dummy constants only.

Run:  python3 tests/test_narrated_video_stress.py
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "narrated-video"
SCRIPTS = PLUGIN / "shared" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bg_stress  # noqa: E402
from narrated_stress_stub import StressStub, stub_mark  # noqa: E402

GRAVE, ACUTE = "\u0300", "\u0301"
ENV_KEYS = ("BG_STRESS_URL", "BG_STRESS_API_KEY", "BG_STRESS_CLIENT", "BGM_STRESS_CLIENT", "CLAUDE_CONFIG_DIR", "PATH")
FAKE_CLIENT = '''"""A fake bg-stress client: dummy constants only."""
import sys
DEFAULT_URL = "{url}"
INFISICAL = ["infisical", "secrets", "get", "BG_STRESS_API_KEY", "--dummy"]
LOGIN_HINT = "dummy-login --here"
sys.exit("this file must never run")
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.saved = {k: os.environ.get(k) for k in ENV_KEYS}
        self.tmp = Path(tempfile.mkdtemp(prefix="nv-stress-"))
        self.cache = self.tmp / "stress"
        os.environ["BG_STRESS_URL"] = "http://127.0.0.1:9"
        os.environ["BG_STRESS_CLIENT"] = str(self.tmp / "none.py")
        os.environ["BGM_STRESS_CLIENT"] = str(self.tmp / "no-bgm.py")
        os.environ.pop("BG_STRESS_API_KEY", None)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        self.saved_consts = (bg_stress.RETRY_DELAY, bg_stress.TIMEOUT)
        bg_stress.RETRY_DELAY, bg_stress.TIMEOUT = 0, 10
        bg_stress._reset_key()

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        bg_stress.RETRY_DELAY, bg_stress.TIMEOUT = self.saved_consts
        bg_stress._reset_key()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake_client(self, url: str = "http://127.0.0.1:9", body: str | None = None, name: str = "stress.py") -> Path:
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body if body is not None else FAKE_CLIENT.format(url=url), encoding="utf-8")
        return path

    def stub(self, **kw) -> StressStub:
        s = StressStub(**kw).start()
        self.addCleanup(s.stop)
        os.environ["BG_STRESS_URL"] = s.url
        return s


class Helpers(Base):
    def test_is_bulgarian(self):
        for tag in ("bg", "bg-BG", "BG_bg", " bg "):
            self.assertTrue(bg_stress.is_bulgarian(tag), tag)
        for tag in (None, "", "en-US", "bgx", "be-BY", 5):
            self.assertFalse(bg_stress.is_bulgarian(tag), tag)

    def test_has_cyrillic_and_acute(self):
        self.assertTrue(bg_stress.has_cyrillic("A кот"))
        self.assertFalse(bg_stress.has_cyrillic("Hello, 42!"))
        self.assertEqual(bg_stress.acute_to_grave("па" + ACUTE + "ра"), "па" + GRAVE + "ра")

    def test_cache_name(self):
        expect = hashlib.sha1(json.dumps([1, "grave", "текст"], ensure_ascii=False).encode()).hexdigest()
        self.assertEqual(bg_stress.cache_name("текст"), expect)

    def test_owner_marked_dali_is_no_check(self):
        self.stub()
        st = bg_stress.Stresser(self.cache)
        st.stress("Ще видим далѝ.")                              # the verb, marked by the owner
        self.assertEqual(st.checks("Ще видим далѝ."), [])
        st.stress("Не знам дали.")                               # the particle, stressed by the stub on idx 0
        self.assertEqual([c["why"] for c in st.checks("Не знам дали.")], ["dali"])

    def test_doubtful(self):
        resp = {"words": [
            {"word": "парата", "idx": 1, "source": "homograph", "conf": 0.55},
            {"word": "Мария", "idx": 0, "source": "unknown", "conf": 0.9},
            {"word": "Дали", "idx": 0, "source": "dictionary", "conf": 1.0},
            {"word": "дали", "idx": 1, "source": "homograph", "conf": 1.0},
            {"word": "далѝ", "idx": 1, "source": "given", "conf": 1.0},
            {"word": "видя", "idx": 1, "source": "given", "conf": 0.1},
        ]}
        self.assertEqual(bg_stress.doubtful(resp), [
            {"word": "парата", "source": "homograph", "conf": 0.55, "why": "conf"},
            {"word": "Дали", "source": "dictionary", "conf": 1.0, "why": "dali"},
            {"word": "дали", "source": "homograph", "conf": 1.0, "why": "conf"},
        ])

    def test_particle_dali_marked_on_its_last_vowel_is_a_check(self):
        """The real server gave „Питайте дали има…" далѝ (idx 1, homograph, conf 1.0) and no check came."""
        self.stub(source="homograph", idx=1)
        st = bg_stress.Stresser(self.cache)
        text = "Питайте дали има домашно."
        self.assertIn("дали" + GRAVE, st.stress(text))
        self.assertEqual(st.checks(text), [{"word": "дали", "source": "homograph", "conf": 1.0, "why": "conf"}])

    def test_old_entry_gets_the_dali_check(self):
        """An entry written before the „далѝ" rule (check []) still lists the „дали" on a hit."""
        self.cache.mkdir(parents=True)
        text = "Питайте дали има домашно. Ще видим далѝ."
        text_in = bg_stress._normal(text)
        out = f"Пи{GRAVE}тайте дали{GRAVE} и{GRAVE}ма дома{GRAVE}шно. Ще ви{GRAVE}дим дали{GRAVE}."
        entry = {"version": 1, "mark": "grave", "in": text_in, "out": out, "check": [], "at": "2026-10-29T11:51:36Z"}
        (self.cache / f"{bg_stress.cache_name(text_in)}.json").write_text(json.dumps(entry, ensure_ascii=False),
                                                                           encoding="utf-8")
        st = bg_stress.Stresser(self.cache, network=False)
        want = [{"word": "дали", "source": "homograph", "conf": 1.0, "why": "conf"}]   # the given далѝ is not listed
        self.assertEqual(st.checks(text), want)
        entry["check"] = want                                    # a new entry: no second copy
        (self.cache / f"{bg_stress.cache_name(text_in)}.json").write_text(json.dumps(entry, ensure_ascii=False),
                                                                           encoding="utf-8")
        self.assertEqual(bg_stress.Stresser(self.cache, network=False).checks(text), want)
        entry.update(out=out.replace(f"дали{GRAVE} и", f"да{GRAVE}ли и"), check=[])       # да̀ли: the old rule's case
        self.assertEqual(bg_stress.late_dali(entry["in"], entry["out"]), [])

    def test_keep_given(self):
        """The author's marks win on their words; the server's marks stay on the others."""
        g = GRAVE
        self.assertEqual(bg_stress.keep_given(f"вижда се{g} повече", f"ви{g}жда се по{g}вече"),
                         f"ви{g}жда се{g} по{g}вече")
        self.assertEqual(bg_stress.keep_given(f"дали{g} е", f"да{g}ли е"), f"дали{g} е")
        self.assertEqual(bg_stress.keep_given("парата", f"па{g}рата"), f"па{g}рата")            # nothing given
        self.assertEqual(bg_stress.keep_given(f"се{g} +а", f"се а"), f"се{g} а")                # texts differ: by word

    def test_owner_mark_the_server_drops_is_kept(self):
        """„сѐ" came back „се" from the real server; the client puts the mark back, on a miss and a hit."""
        self.stub(ignore_given=True)
        text = "Детето вижда сѐ повече точки."
        want = f"Де{GRAVE}тето ви{GRAVE}жда се{GRAVE} по{GRAVE}вече то{GRAVE}чки."
        st = bg_stress.Stresser(self.cache)
        self.assertEqual(st.stress(text), want)
        text_in = bg_stress._normal(text)
        path = self.cache / f"{bg_stress.cache_name(text_in)}.json"
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["out"], want)
        entry = json.loads(path.read_text(encoding="utf-8"))
        entry["out"] = want.replace("се" + GRAVE, "се")          # an entry written before the fix
        path.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(bg_stress.Stresser(self.cache).stress(text), want)


class Client(Base):
    def test_grave_sent_and_entry_format(self):
        stub = self.stub()
        st = bg_stress.Stresser(self.cache)
        text = "Ще видя дали парата е достатъчна."
        self.assertEqual(st.stress(text), stub_mark(text))
        self.assertEqual(stub.requests, [{"text": text, "mark": "grave"}])
        self.assertNotIn("X-API-Key", stub.headers[0])          # local server: no key
        files = sorted(self.cache.iterdir())
        self.assertEqual([f.name for f in files], [bg_stress.cache_name(text) + ".json"])
        entry = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(set(entry), {"version", "mark", "in", "out", "check", "at", "source"})
        self.assertEqual((entry["version"], entry["mark"], entry["in"], entry["out"]), (1, "grave", text, stub_mark(text)))
        self.assertTrue(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", entry["at"]), entry["at"])
        self.assertEqual(entry["check"], [{"word": "дали", "source": "dictionary", "conf": 1.0, "why": "dali"}])
        self.assertEqual((st.hits, st.calls), (0, 1))

    def test_cache_hit_makes_no_request(self):
        stub = self.stub()
        bg_stress.Stresser(self.cache).stress("Парата е тук.")
        st = bg_stress.Stresser(self.cache)
        self.assertEqual(st.stress("Парата е тук."), stub_mark("Парата е тук."))
        self.assertEqual((len(stub.requests), st.hits, st.calls), (1, 1, 0))

    def test_checks_from_entry(self):
        self.stub(source="homograph", conf=0.4)
        bg_stress.Stresser(self.cache).stress("Парата")
        st = bg_stress.Stresser(self.cache, network=False)
        self.assertEqual(st.checks("Парата"), [{"word": "Парата", "source": "homograph", "conf": 0.4, "why": "conf"}])
        self.assertEqual(st.checks("Друго"), [])

    def test_write_false_leaves_no_file(self):
        stub = self.stub()
        st = bg_stress.Stresser(self.cache, write=False)
        self.assertEqual(st.stress("Парата"), stub_mark("Парата"))
        self.assertFalse(self.cache.exists())
        st.stress("Парата")                                     # remembered in this process
        self.assertEqual(len(stub.requests), 1)

    def test_network_false_raises_pending(self):
        stub = self.stub()
        st = bg_stress.Stresser(self.cache, network=False, write=False)
        with self.assertRaises(bg_stress.StressPending):
            st.stress("Парата е тук.")
        self.assertEqual(stub.requests, [])
        self.assertFalse(self.cache.exists())

    def test_latin_only_not_sent(self):
        stub = self.stub()
        st = bg_stress.Stresser(self.cache)
        self.assertEqual(st.stress("Open the menu, then 42."), "Open the menu, then 42.")
        self.assertEqual(stub.requests, [])
        self.assertFalse(self.cache.exists())

    def test_acute_and_precomposed_split_before_sending(self):
        stub = self.stub()
        st = bg_stress.Stresser(self.cache)
        out = st.stress("па" + ACUTE + "рата и \u045d")
        sent = stub.requests[0]["text"]
        self.assertEqual(sent, "па" + GRAVE + "рата и и" + GRAVE)
        self.assertNotIn(ACUTE, sent)
        self.assertNotIn("\u045d", out)
        self.assertTrue(out.startswith("па" + GRAVE + "рата"))  # an owner mark is kept

    def test_503_then_200_retries_once(self):
        stub = self.stub(fail_first=1)
        self.assertEqual(bg_stress.Stresser(self.cache).stress("Парата"), stub_mark("Парата"))
        self.assertEqual(len(stub.requests), 2)

    def test_503_twice_is_an_error(self):
        stub = self.stub(fail_first=2)
        with self.assertRaises(bg_stress.StressError) as cm:
            bg_stress.Stresser(self.cache).stress("Парата")
        self.assertEqual(str(cm.exception), f"bg-stress: HTTP 503 from {stub.url}/api/stress: cold start")
        self.assertEqual(len(stub.requests), 2)

    def test_server_error_text(self):
        stub = self.stub(status=500, error="RuntimeError: счупено")
        with self.assertRaises(bg_stress.StressError) as cm:
            bg_stress.Stresser(self.cache).stress("Парата")
        self.assertEqual(str(cm.exception), f"bg-stress: HTTP 500 from {stub.url}/api/stress: RuntimeError: счупено")

    def test_over_max_chars(self):
        stub = self.stub()
        with self.assertRaises(bg_stress.StressError):
            bg_stress.Stresser(self.cache).stress("а" * (bg_stress.MAX_CHARS + 1))
        self.assertEqual(stub.requests, [])

    def test_two_processes_one_entry(self):
        stub = self.stub(delay=0.5)
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import bg_stress; from pathlib import Path; "
                "print(bg_stress.Stresser(Path(sys.argv[2])).stress('Парата е тук.'))")
        procs = [subprocess.Popen([sys.executable, "-c", code, str(SCRIPTS), str(self.cache)],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        outs = [p.communicate(timeout=30) for p in procs]
        for p, (out, err) in zip(procs, outs):
            self.assertEqual(p.returncode, 0, err)
            self.assertEqual(out.strip(), stub_mark("Парата е тук."))
        self.assertIn(len(stub.requests), (1, 2))
        files = list(self.cache.iterdir())
        self.assertEqual([f.suffix for f in files], [".json"])
        self.assertEqual(json.loads(files[0].read_text(encoding="utf-8"))["out"], stub_mark("Парата е тук."))


class Settings(Base):
    def test_env_wins(self):
        self.fake_client(url="http://127.0.0.1:1")
        os.environ["BG_STRESS_CLIENT"] = str(self.tmp / "stress.py")
        os.environ["BG_STRESS_URL"] = "http://127.0.0.1:7/"
        self.assertEqual(bg_stress.settings(), ("http://127.0.0.1:7", None))

    def test_client_env_gives_default_url(self):
        stub = StressStub().start()
        self.addCleanup(stub.stop)
        path = self.fake_client(url=stub.url)
        os.environ.pop("BG_STRESS_URL")
        os.environ["BG_STRESS_CLIENT"] = str(path)
        self.assertEqual(bg_stress.find_client(), path)
        self.assertEqual(bg_stress.client_constants(path), {
            "DEFAULT_URL": stub.url, "INFISICAL": ["infisical", "secrets", "get", "BG_STRESS_API_KEY", "--dummy"],
            "LOGIN_HINT": "dummy-login --here"})
        self.assertEqual(bg_stress.Stresser(self.cache).stress("Парата"), stub_mark("Парата"))
        self.assertEqual(len(stub.requests), 1)                  # parsed, not run: the fake exits on import

    def test_installed_plugins_json(self):
        install = self.tmp / "cache" / "bg-stress" / "9.9.9"
        client = self.fake_client(url="http://127.0.0.1:5", name="cache/bg-stress/9.9.9/" + bg_stress.CLIENT_REL)
        conf = self.tmp / "config"
        (conf / "plugins").mkdir(parents=True)
        (conf / "plugins" / "installed_plugins.json").write_text(json.dumps({"plugins": {
            "other@m": [{"installPath": str(self.tmp / "nope")}],
            "bg-stress@m": [{"installPath": str(self.tmp / "missing")}, {"installPath": str(install)}]}}),
            encoding="utf-8")
        os.environ.pop("BG_STRESS_CLIENT")
        os.environ.pop("BG_STRESS_URL")
        os.environ["CLAUDE_CONFIG_DIR"] = str(conf)
        self.assertEqual(bg_stress.find_client(), client)
        self.assertEqual(bg_stress.settings(), ("http://127.0.0.1:5", None))

    def test_client_without_constants(self):
        path = self.fake_client(body='DEFAULT_URL = "http://127.0.0.1:9"\nINFISICAL = make()\n')
        os.environ.pop("BG_STRESS_URL")
        os.environ["BG_STRESS_CLIENT"] = str(path)
        with self.assertRaises(bg_stress.StressError) as cm:
            bg_stress.settings()
        self.assertEqual(str(cm.exception), f"bg-stress: {path}: no INFISICAL constant readable (DEFAULT_URL, "
                         "INFISICAL, LOGIN_HINT); update the bg-stress plugin or set BG_STRESS_URL and BG_STRESS_API_KEY")

    def test_nothing_found(self):
        os.environ.pop("BG_STRESS_URL")
        with self.assertRaises(bg_stress.StressError) as cm:
            bg_stress.Stresser(self.cache).stress("Парата")
        self.assertEqual(str(cm.exception), bg_stress.NO_SERVER_KNOWN)
        self.assertTrue(str(cm.exception).startswith("bg-stress: no server known: set BG_STRESS_URL"))
        self.assertIn("install the bgm-stress plugin", str(cm.exception))

    def key_error(self) -> str:
        with self.assertRaises(bg_stress.StressError) as cm:
            bg_stress.Stresser(self.cache).stress("Парата")
        return str(cm.exception)

    def test_key_without_infisical_on_path(self):
        os.environ["BG_STRESS_URL"] = "http://192.0.2.1:9"     # not local, never reached
        os.environ["BG_STRESS_CLIENT"] = str(self.fake_client())
        os.environ["PATH"] = str(self.tmp / "empty-bin")
        self.assertEqual(self.key_error(), "bg-stress: no API key and no infisical CLI: install the infisical CLI, "
                         "then dummy-login --here; or set BG_STRESS_API_KEY")

    def test_key_infisical_gives_nothing(self):
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "infisical"
        fake.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        fake.chmod(0o755)
        os.environ["BG_STRESS_URL"] = "http://192.0.2.1:9"
        os.environ["BG_STRESS_CLIENT"] = str(self.fake_client())
        os.environ["PATH"] = str(bin_dir)
        self.assertEqual(self.key_error(),
                         "bg-stress: no API key: set BG_STRESS_API_KEY, or run in a terminal: dummy-login --here")

    def test_key_no_plugin(self):
        os.environ["BG_STRESS_URL"] = "http://192.0.2.1:9"
        self.assertEqual(self.key_error(),
                         "bg-stress: no API key: set BG_STRESS_API_KEY (no bg-stress plugin to read the key from)")

    def test_key_from_env_is_sent(self):
        # A local url needs no key; _post with a key getter sends it as X-API-Key.
        stub = self.stub()
        url, key = bg_stress.settings()
        self.assertIsNone(key)
        os.environ["BG_STRESS_API_KEY"] = "k-123"
        answer = bg_stress._post(stub.url, lambda: os.environ["BG_STRESS_API_KEY"], "Парата")
        self.assertEqual(answer["text"], stub_mark("Парата"))
        self.assertEqual(stub.headers[0].get("X-API-Key"), "k-123")

    def test_redirect_not_followed_key_not_resent(self):
        target = StressStub().start()
        self.addCleanup(target.stop)
        stub = self.stub(location=target.url + "/api/stress")
        with self.assertRaises(bg_stress.StressError) as cm:
            bg_stress._post(stub.url, lambda: "k-SECRET-9", "Парата")
        self.assertEqual(str(cm.exception), f"bg-stress: HTTP 302 from {stub.url}/api/stress: redirect to "
                         f"{target.url}/api/stress; set BG_STRESS_URL to the final address")
        self.assertEqual(len(stub.requests), 1)
        self.assertEqual((target.requests, target.headers), ([], []))

    def test_key_masked_in_error_text(self):
        stub = self.stub(status=500, error="bad key k-SECRET-9 here")
        with self.assertRaises(bg_stress.StressError) as cm:
            bg_stress._post(stub.url, lambda: "k-SECRET-9", "Парата")
        self.assertEqual(str(cm.exception), f"bg-stress: HTTP 500 from {stub.url}/api/stress: bad key *** here")

    def test_401(self):
        os.environ["BG_STRESS_CLIENT"] = str(self.fake_client())
        stub = self.stub(status=401, error="bad key")
        self.assertEqual(self.key_error(), f"bg-stress: HTTP 401 from {stub.url}/api/stress: the API key is wrong "
                         "or old; run dummy-login --here")

    def test_port_9_no_server(self):
        err = self.key_error()
        self.assertTrue(err.startswith("bg-stress: no server at http://127.0.0.1:9 ("), err)
        self.assertTrue(err.endswith("): the server did not answer, try again in a minute; or set BG_STRESS_URL "
                                     "to a local bg-stress server"), err)


class NoServerConstants(unittest.TestCase):
    """narrated-video carries no server URL and no Infisical id (checked without writing them here)."""

    def test_plugin_has_no_server_constants(self):
        banned = [re.compile(r"run\.app"), re.compile(r"projectId"), re.compile(r"infisical\.com"),
                  re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")]
        real = ROOT / "plugins" / "bg-stress" / bg_stress.CLIENT_REL
        if real.is_file():
            consts = {}
            for node in ast.parse(real.read_text(encoding="utf-8")).body:
                if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                    try:
                        consts[node.targets[0].id] = ast.literal_eval(node.value)
                    except ValueError:
                        pass
            banned.append(re.compile(re.escape(urllib_host(consts.get("DEFAULT_URL", "")) or "\0")))
            banned += [re.compile(re.escape(a.split("=", 1)[1])) for a in consts.get("INFISICAL", [])
                       if a.startswith("--projectId=")]
        hits = []
        for path in PLUGIN.rglob("*"):
            if not path.is_file() or path.suffix in (".png", ".jpg", ".mp4", ".webm", ".mp3", ".wav", ".woff2"):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            hits += [f"{path.relative_to(ROOT)}: {b.pattern}" for b in banned if b.search(text)]
        self.assertEqual(hits, [])


def urllib_host(url: str) -> str:
    from urllib.parse import urlparse
    return urlparse(url).hostname or ""


if __name__ == "__main__":
    unittest.main()
