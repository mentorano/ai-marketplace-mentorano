#!/usr/bin/env python3
"""Tests for plugins/narrated-video/shared/scripts/tts.py and transcribe.py.

No network: urllib.request.urlopen is mocked. Cases that need numpy skip when it is missing.

Run:  python3 tests/test_tutorial_video_tts.py
"""
from __future__ import annotations

import base64
import contextlib
import importlib.util
import io
import json
import math
import os
import re
import shutil
import struct
import sys
import tempfile
import unittest
import urllib.error
import wave
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SHARED = ROOT / "plugins" / "narrated-video" / "shared"
SCRIPTS = SHARED / "scripts"
LEXICON_BG = SHARED / "examples" / "lexicon-bg.json"
KEY = "test-key-0123456789"


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


tts = load("tts")
transcribe = load("transcribe")
NUMPY = tts.np is not None
LABELS = {"app": "web-shop", "feature": "narrated-video", "env": "dev", "user": "jane"}
NO_NUMPY = "numpy is not installed; the pitch picker and the full runs need it"


def sine_pcm(hz, seconds=1.0, rate=24000, amp=0.3):
    n = int(rate * seconds)
    return b"".join(struct.pack("<h", int(amp * 32767 * math.sin(2 * math.pi * hz * i / rate))) for i in range(n))


def audio_answer(pcm, mime="audio/L16;codec=pcm;rate=24000"):
    data = base64.b64encode(pcm).decode()
    return {"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": mime, "data": data}}]},
                            "finishReason": "STOP"}]}


def interaction_answer(pcm, mime="audio/L16;codec=pcm;rate=24000"):
    data = base64.b64encode(pcm).decode()
    return {"status": "completed", "steps": [{"content": [{"type": "audio", "mime_type": mime, "data": data}]}]}


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Recorder:
    """Stands in for urlopen: records each Request and answers from a list (an exception is raised)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return FakeResponse(json.dumps(answer).encode())


def http_error(code, body=b"{}"):
    return urllib.error.HTTPError("https://example.invalid", code, "err", {}, io.BytesIO(body))


def env(**values):
    clean = {k: v for k, v in os.environ.items() if k not in ("GEMINI_API_KEY", "GOOGLE_CLOUD_PROJECT")}
    clean.update(values)
    return mock.patch.dict(os.environ, clean, clear=True)


@contextlib.contextmanager
def vertex_login():
    """A Vertex token with no google-auth, and cost labels that do not depend on this checkout or user."""
    creds = mock.Mock(spec=["token"], token="tok")
    with mock.patch.object(tts, "refreshed_credentials", return_value=creds), \
            mock.patch.object(tts.cost_labels, "vertex_labels", side_effect=lambda f: {**LABELS, "feature": f}):
        yield


def exit_code(fn, *args):
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
        try:
            fn(*args)
        except SystemExit as e:
            return e.code, stderr.getvalue()
    return None, stderr.getvalue()


class BackendTest(unittest.TestCase):
    def test_auto_picks_gemini_when_key_set(self):
        with env(GEMINI_API_KEY=KEY):
            self.assertEqual(tts.resolve_backend("auto"), "gemini")

    def test_auto_picks_vertex_without_key(self):
        with env():
            self.assertEqual(tts.resolve_backend("auto"), "vertex")

    def test_explicit_backend_wins(self):
        with env(GEMINI_API_KEY=KEY):
            self.assertEqual(tts.resolve_backend("vertex"), "vertex")

    def test_vertex_without_project_exits_2(self):
        with env():
            code, err = exit_code(tts.connect, "vertex", tts.MODEL, None, "global")
        self.assertEqual(code, 2)
        self.assertIn("GOOGLE_CLOUD_PROJECT", err)

    def test_gemini_without_key_exits_2(self):
        with env():
            code, _ = exit_code(tts.endpoint, "gemini", tts.MODEL, None, "global")
        self.assertEqual(code, 2)

    def test_vertex_missing_google_auth_exits_2_with_hint(self):
        blocked = {"google": None, "google.auth": None, "google.auth.transport.requests": None}
        with env(GOOGLE_CLOUD_PROJECT="p"), mock.patch.dict(sys.modules, blocked):
            code, err = exit_code(tts.connect, "vertex", tts.MODEL, "p", "global")
        self.assertEqual(code, 2)
        self.assertIn("google-auth[requests]", err)

    def test_check_credentials_gemini_never_prints_key(self):
        out = io.StringIO()
        with env(GEMINI_API_KEY=KEY), contextlib.redirect_stdout(out):
            tts.main(["--check-credentials", "--backend", "gemini"])
        self.assertEqual(out.getvalue().strip(), "gemini api key: set")

    def test_run_log_names_credential_kind_not_email(self):
        creds = mock.Mock(spec=["service_account_email", "token"], service_account_email="tts@proj.example",
                          token="tok")
        with env(), mock.patch.object(tts, "refreshed_credentials", return_value=creds), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            url, headers = tts.connect("vertex", tts.MODEL, "proj", "global")
        self.assertIn("service account", err.getvalue())
        self.assertNotIn("tts@proj.example", err.getvalue())
        self.assertEqual(headers["Authorization"], "Bearer tok")
        self.assertIn("tts@proj.example", tts.describe(creds))
        adc = mock.Mock(spec=["token"], token="t")
        self.assertTrue(tts.describe(adc, email=False).endswith(" user ADC"))

    def test_check_credentials_vertex_shows_email(self):
        creds = mock.Mock(spec=["service_account_email", "token"], service_account_email="tts@proj.example")
        with env(), mock.patch.object(tts, "refreshed_credentials", return_value=creds):
            self.assertTrue(tts.check_credentials("vertex").endswith(" tts@proj.example"))

    def test_project_defaults_to_env(self):
        with env(GOOGLE_CLOUD_PROJECT="my-proj"):
            a = tts.parse_args(["in.txt", "out.wav"])
        self.assertEqual(a.project, "my-proj")
        self.assertEqual((a.location, a.model, a.voice, a.temperature, a.seed, a.parallel),
                         ("global", "gemini-3.8-flash-tts", "Algieba", 0.3, 1, 3))
        self.assertEqual(a.gemini_transport, "interactions")

    def test_transcribe_has_no_transport_flag(self):
        self.assertFalse(hasattr(transcribe.parse_args(["a.wav"]), "gemini_transport"))


class RequestTest(unittest.TestCase):
    def test_gemini_url_and_header_carry_key_only_in_header(self):
        with env(GEMINI_API_KEY=KEY):
            url, headers = tts.endpoint("gemini", "m-1", None, "global")
        self.assertEqual(url, "https://generativelanguage.googleapis.com/v1beta/models/m-1:generateContent")
        self.assertNotIn(KEY, url)
        self.assertEqual(headers["x-goog-api-key"], KEY)
        self.assertNotIn("Authorization", headers)

    def test_vertex_url_and_bearer(self):
        with env():
            url, headers = tts.endpoint("vertex", "m-1", "proj", "global", "tok")
        self.assertEqual(url, "https://aiplatform.googleapis.com/v1/projects/proj/locations/global"
                              "/publishers/google/models/m-1:generateContent")
        self.assertEqual(headers["Authorization"], "Bearer tok")
        self.assertNotIn("x-goog-api-key", headers)

    def test_body_puts_style_in_speech_metadata(self):
        body = tts.request_body("Hello", "calm", tts.generation_config("Algieba", 0.3, 1))
        part = body["contents"][0]["parts"][0]
        self.assertEqual(part, {"text": "Hello", "speech_metadata": {"style": "calm"}})
        gen = body["generationConfig"]
        self.assertEqual(gen["responseModalities"], ["AUDIO"])
        self.assertEqual(gen["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"], "Algieba")
        self.assertEqual((gen["temperature"], gen["seed"]), (0.3, 1))

    def test_negative_temperature_and_seed_are_omitted(self):
        gen = tts.generation_config("Algieba", -1, -1)
        self.assertNotIn("temperature", gen)
        self.assertNotIn("seed", gen)

    def test_same_body_sent_to_both_backends(self):
        body = tts.request_body("Hi", "s", tts.generation_config("Algieba", 0.3, 1))
        sent = {}
        for backend, kw in (("gemini", {}), ("vertex", {"token": "tok"})):
            rec = Recorder(audio_answer(b"\0\0" * 10))
            with env(GEMINI_API_KEY=KEY), mock.patch("urllib.request.urlopen", rec):
                url, headers = tts.endpoint(backend, "m", "p", "global", **kw)
                tts.send(url, headers, body, tts.parse_audio)
            req = rec.requests[0]
            self.assertNotIn(KEY, req.full_url)
            self.assertEqual(req.get_method(), "POST")
            sent[backend] = json.loads(req.data)
        self.assertEqual(sent["gemini"], sent["vertex"])
        self.assertEqual(rec.requests[0].get_header("Authorization"), "Bearer tok")


class InteractionsTest(unittest.TestCase):
    """The default gemini transport: POST /v1beta/interactions, model in the body, key in the header."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.src = self.tmp / "in.txt"
        self.src.write_text("A line long enough to get exactly one take from the picker.", encoding="utf-8")
        mock.patch("time.sleep").start()
        self.addCleanup(mock.patch.stopall)

    def run_main(self, *args, answer=None, **environ):
        rec = Recorder(answer or interaction_answer(b"\0\0" * 240))
        stdout = io.StringIO()
        with env(**environ), mock.patch("urllib.request.urlopen", rec), contextlib.redirect_stdout(stdout), \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            tts.main([str(self.src), str(self.tmp / "o.wav"), *args])
        return rec, stdout.getvalue().strip(), stderr.getvalue()

    def test_endpoint_url_has_no_model_and_no_key(self):
        with env(GEMINI_API_KEY=KEY):
            url, headers = tts.endpoint("gemini", "m-1", None, "global", transport="interactions")
        self.assertEqual(url, "https://generativelanguage.googleapis.com/v1beta/interactions")
        self.assertEqual(headers, {"Content-Type": "application/json", "x-goog-api-key": KEY})

    def test_exact_body(self):
        self.assertEqual(tts.interaction_body("m-1", "Hello", "calm", "Algieba"), {
            "model": "m-1",
            "input": [{"type": "user_input", "content": [
                {"type": "text", "text": "Hello", "annotations": [{"type": "speech_metadata", "style": "calm"}]}]}],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": "Algieba"}]},
        })

    @unittest.skipUnless(NUMPY, NO_NUMPY)
    def test_default_gemini_run_uses_interactions(self):
        rec, line, err = self.run_main("--backend", "gemini", "--style", "calm", GEMINI_API_KEY=KEY)
        self.assertEqual(len(rec.requests), 1)
        req = rec.requests[0]
        self.assertEqual(req.full_url, tts.INTERACTIONS_URL)
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("X-goog-api-key"), KEY)
        self.assertEqual(json.loads(req.data), tts.interaction_body(tts.MODEL, self.src.read_text(), "calm", "Algieba"))
        self.assertRegex(line, LOG_RE)
        self.assertIn("backend=gemini", line)
        self.assertIn("temperature=- seed=-", line)
        self.assertNotIn(KEY, line + err)
        with wave.open(str(self.tmp / "o.wav")) as w:
            self.assertEqual((w.getframerate(), w.getnframes()), (24000, 240))

    @unittest.skipUnless(NUMPY, NO_NUMPY)
    def test_note_once_when_temperature_or_seed_dropped(self):
        note = "note: interactions transport sends no temperature/seed; pick takes by pitch (--takes) " \
               "or use --gemini-transport generate"
        _, _, err = self.run_main("--backend", "gemini", GEMINI_API_KEY=KEY)
        self.assertEqual(err.count(note), 1)
        _, _, err = self.run_main("--backend", "gemini", "--seed", "-1", GEMINI_API_KEY=KEY)
        self.assertEqual(err.count(note), 1)
        _, _, err = self.run_main("--backend", "gemini", "--temperature", "-1", "--seed", "-1", GEMINI_API_KEY=KEY)
        self.assertNotIn("note:", err)
        _, _, err = self.run_main("--backend", "gemini", "--gemini-transport", "generate",
                                  answer=audio_answer(b"\0\0" * 240), GEMINI_API_KEY=KEY)
        self.assertNotIn("note:", err)

    @unittest.skipUnless(NUMPY, NO_NUMPY)
    def test_auto_with_key_uses_interactions(self):
        rec, _, _ = self.run_main(GEMINI_API_KEY=KEY)
        self.assertEqual(rec.requests[0].full_url, tts.INTERACTIONS_URL)

    @unittest.skipUnless(NUMPY, NO_NUMPY)
    def test_generate_transport_is_unchanged(self):
        rec, line, _ = self.run_main("--backend", "gemini", "--gemini-transport", "generate", "--style", "calm",
                                     answer=audio_answer(b"\0\0" * 240), GEMINI_API_KEY=KEY)
        req = rec.requests[0]
        self.assertEqual(req.full_url, tts.GEMINI_URL.format(model=tts.MODEL))
        self.assertEqual(json.loads(req.data), tts.request_body(self.src.read_text(), "calm",
                                                                tts.generation_config("Algieba", 0.3, 1)))
        self.assertIn("temperature=0.3 seed=1", line)

    @unittest.skipUnless(NUMPY, NO_NUMPY)
    def test_vertex_ignores_the_flag(self):
        with vertex_login():
            rec, line, _ = self.run_main("--backend", "vertex", "--gemini-transport", "interactions", "--project", "p",
                                         answer=audio_answer(b"\0\0" * 240), GEMINI_API_KEY=KEY)
        req = rec.requests[0]
        self.assertTrue(req.full_url.endswith("/projects/p/locations/global/publishers/google/models/"
                                              f"{tts.MODEL}:generateContent"))
        self.assertEqual(req.get_header("Authorization"), "Bearer tok")
        self.assertIsNone(req.get_header("X-goog-api-key"))
        self.assertIn("contents", json.loads(req.data))
        self.assertIn("temperature=0.3 seed=1", line)

    @unittest.skipUnless(NUMPY, NO_NUMPY)
    def test_every_vertex_take_carries_the_cost_labels(self):
        with vertex_login():
            rec, _, _ = self.run_main("--backend", "vertex", "--project", "p", "--style", "calm", "--takes", "2",
                                      answer=audio_answer(b"\0\0" * 240))
        bodies = [json.loads(r.data) for r in rec.requests]
        self.assertEqual([b.pop("labels", None) for b in bodies], [LABELS, LABELS])
        self.assertIn(tts.request_body(self.src.read_text(), "calm", tts.generation_config("Algieba", 0.3, 1)), bodies)

    def test_parses_l16_and_wav(self):
        data, mime = tts.parse_interaction_audio(interaction_answer(b"\1\0\2\0"))
        self.assertEqual((data, tts.to_pcm(data, mime)), (b"\1\0\2\0", b"\1\0\2\0"))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(b"\3\0")
        data, mime = tts.parse_interaction_audio(interaction_answer(buf.getvalue(), "audio/wav"))
        self.assertEqual((mime, tts.to_pcm(data, mime)), ("audio/wav", b"\3\0"))

    def test_no_audio_is_retried_and_key_scrubbed(self):
        empty = {"status": "failed", "steps": [{"content": [{"type": "text", "text": f"echo {KEY}"}]}]}
        rec = Recorder(empty, {}, interaction_answer(b"\0\0"))
        with env(GEMINI_API_KEY=KEY), mock.patch("urllib.request.urlopen", rec), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            data, _ = tts.send(tts.INTERACTIONS_URL, {}, {}, tts.parse_interaction_audio)
        self.assertEqual((data, len(rec.requests)), (b"\0\0", 3))
        self.assertIn("status=failed", err.getvalue())
        self.assertIn("steps=0", err.getvalue())
        self.assertNotIn(KEY, err.getvalue())

    def test_400_never_shows_key(self):
        rec = Recorder(http_error(400, f'{{"error": "bad key {KEY}"}}'.encode()))
        with self.assertRaises(SystemExit) as cm:
            with env(GEMINI_API_KEY=KEY), mock.patch("urllib.request.urlopen", rec):
                tts.send(tts.INTERACTIONS_URL, {}, {}, tts.parse_interaction_audio)
        self.assertEqual(len(rec.requests), 1)
        self.assertNotIn(KEY, str(cm.exception.code))

    @unittest.skipUnless(NUMPY, NO_NUMPY)
    def test_short_line_takes_are_labelled_by_index(self):
        self.src.write_text("Import", encoding="utf-8")
        pitches = iter([240.0, 82.0, 122.0, 200.0, 90.0, 160.0])
        requests = []

        def urlopen(req, timeout=None):
            requests.append(req)
            return FakeResponse(json.dumps(interaction_answer(sine_pcm(next(pitches), 0.5))).encode())

        stdout = io.StringIO()
        with env(GEMINI_API_KEY=KEY), mock.patch("urllib.request.urlopen", urlopen), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
            tts.main([str(self.src), str(self.tmp / "o.wav"), "--parallel", "1"])
        line = stdout.getvalue().strip()
        self.assertRegex(line, LOG_RE)
        self.assertIn("take 1: 2", line)
        self.assertIn("kept take 3", line)
        self.assertNotIn("seed 1:", line)
        self.assertEqual(len(requests), 6)
        self.assertTrue(all("generation_config" in json.loads(r.data) for r in requests))


class ResponseTest(unittest.TestCase):
    def setUp(self):
        self.sleep = mock.patch("time.sleep").start()
        self.addCleanup(mock.patch.stopall)

    def test_parses_l16(self):
        data, mime = tts.parse_audio(audio_answer(b"\1\0\2\0"))
        self.assertEqual(data, b"\1\0\2\0")
        self.assertIn("rate=24000", mime)

    def test_no_audio_reports_finish_reason_and_text(self):
        answer = {"candidates": [{"finishReason": "OTHER", "content": {"parts": [{"text": "I cannot " * 50}]}}]}
        with self.assertRaises(ValueError) as cm:
            tts.parse_audio(answer)
        self.assertIn("finishReason=OTHER", str(cm.exception))
        self.assertIn("I cannot", str(cm.exception))
        self.assertLess(len(str(cm.exception)), 320)

    def test_no_audio_is_retried(self):
        empty = {"candidates": [{"finishReason": "OTHER", "content": {"parts": []}}]}
        rec = Recorder(empty, audio_answer(b"\0\0"))
        with mock.patch("urllib.request.urlopen", rec), contextlib.redirect_stderr(io.StringIO()) as err:
            data, _ = tts.send("https://x.invalid", {}, {}, tts.parse_audio)
        self.assertEqual(data, b"\0\0")
        self.assertEqual(len(rec.requests), 2)
        self.assertIn("finishReason=OTHER", err.getvalue())

    def test_retries_429_with_backoff(self):
        rec = Recorder(http_error(429), http_error(503), audio_answer(b"\0\0"))
        with mock.patch("urllib.request.urlopen", rec), contextlib.redirect_stderr(io.StringIO()):
            tts.send("https://x.invalid", {}, {}, tts.parse_audio)
        waits = [c.args[0] for c in self.sleep.call_args_list]
        self.assertEqual(len(waits), 2)
        self.assertTrue(3 <= waits[0] < 4 and 6 <= waits[1] < 7, waits)

    def test_gives_up_after_six_tries(self):
        rec = Recorder(http_error(500))
        with mock.patch("urllib.request.urlopen", rec), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                tts.send("https://x.invalid", {}, {}, tts.parse_audio)
        self.assertEqual(len(rec.requests), tts.TRIES)

    def test_400_fails_at_once_and_never_shows_key(self):
        rec = Recorder(http_error(400, f'{{"error": "bad key {KEY}"}}'.encode()))
        with env(GEMINI_API_KEY=KEY), mock.patch("urllib.request.urlopen", rec):
            with self.assertRaises(SystemExit) as cm:
                tts.send("https://x.invalid", {}, {}, tts.parse_audio)
        self.assertEqual(len(rec.requests), 1)
        self.assertNotIn(KEY, str(cm.exception.code))
        self.assertIn("HTTP 400", str(cm.exception.code))

    def test_key_cut_at_the_limit_is_still_hidden(self):
        body = b"x" * 190 + KEY.encode()
        rec = Recorder(http_error(400, body))
        with env(GEMINI_API_KEY=KEY), mock.patch("urllib.request.urlopen", rec):
            with self.assertRaises(SystemExit) as cm:
                tts.send("https://x.invalid", {}, {}, tts.parse_audio)
        self.assertNotIn(KEY[:10], str(cm.exception.code))
        answer = {"candidates": [{"finishReason": "OTHER", "content": {"parts": [{"text": "y" * 190 + KEY}]}}]}
        rec = Recorder(answer)
        with env(GEMINI_API_KEY=KEY), mock.patch("urllib.request.urlopen", rec), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as cm:
                tts.send("https://x.invalid", {}, {}, tts.parse_audio)
        self.assertNotIn(KEY[:10], str(cm.exception.code) + err.getvalue())

    def test_wav_at_24k_passes_through(self):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(b"\1\0\2\0")
        self.assertEqual(tts.to_pcm(buf.getvalue(), "audio/wav"), b"\1\0\2\0")

    def test_l16_at_24k_passes_through(self):
        self.assertEqual(tts.to_pcm(b"\1\0", "audio/L16;rate=24000"), b"\1\0")


class PickTakeTest(unittest.TestCase):
    def test_octave_up_and_down_weigh_the_same(self):
        # 240 Hz is +12 st from 120, 60 Hz is -12 st; 125 Hz is the only near one.
        self.assertEqual(tts.pick_take([240.0, 60.0, 125.0], 120.0), 2)
        self.assertEqual(tts.pick_take([239.0, 61.0], 120.0), 1)  # -11.7 st beats +11.9 st

    def test_semitones_not_hertz(self):
        # 100 Hz is 20 Hz but 3.16 st below 120; 150 Hz is 30 Hz but 3.86 st above, so 100 wins.
        self.assertEqual(tts.pick_take([150.0, 100.0], 120.0), 1)

    def test_unvoiced_takes_are_ignored(self):
        self.assertEqual(tts.pick_take([None, 200.0, 118.0], 120.0), 2)

    def test_all_unvoiced_keeps_first(self):
        self.assertEqual(tts.pick_take([None, None], 120.0), 0)

    def test_without_target_uses_takes_median(self):
        self.assertEqual(tts.pick_take([100.0, 140.0, 300.0], None), 1)

    def test_short_lines_get_six_takes(self):
        self.assertEqual(tts.take_count("x" * 45, 0), 6)
        self.assertEqual(tts.take_count("x" * 46, 0), 1)
        self.assertEqual(tts.take_count("x" * 10, 2), 2)


class LexiconStyleTest(unittest.TestCase):
    def test_example_lexicon_replaces_whole_words(self):
        spoken, voice_f0 = tts.load_lexicon(LEXICON_BG)
        self.assertEqual(voice_f0, {"Algieba": 120.0})
        self.assertTrue(all("\u0300" in v for v in spoken.values()))
        caption = "\u0418\u043c\u043f\u043e\u0440\u0442 \u0438 \u0440\u0435\u0433\u0438\u0441\u0442\u0440\u0438; \u0418\u043c\u043f\u043e\u0440\u0442\u0438\u0440\u0430\u043d\u0435 \u043e\u0441\u0442\u0430\u0432\u0430."
        said = tts.spoken_text(caption, spoken)
        self.assertEqual(said, "\u0418\u043c\u043f\u043e\u0300\u0440\u0442 \u0438 \u0440\u0435\u0433\u0438\u0300\u0441\u0442\u0440\u0438; \u0418\u043c\u043f\u043e\u0440\u0442\u0438\u0440\u0430\u043d\u0435 \u043e\u0441\u0442\u0430\u0432\u0430.")
        self.assertEqual(caption, "\u0418\u043c\u043f\u043e\u0440\u0442 \u0438 \u0440\u0435\u0433\u0438\u0441\u0442\u0440\u0438; \u0418\u043c\u043f\u043e\u0440\u0442\u0438\u0440\u0430\u043d\u0435 \u043e\u0441\u0442\u0430\u0432\u0430.")

    def test_without_lexicon_no_replacement_and_default_table(self):
        spoken, voice_f0 = tts.load_lexicon(None)
        self.assertEqual(spoken, {})
        self.assertEqual(voice_f0, {"Algieba": 120.0})
        self.assertEqual(tts.spoken_text("Import", spoken), "Import")

    def test_replacement_is_literal(self):
        self.assertEqual(tts.spoken_text("say a.b now", {"a.b": r"A\1 B"}), r"say A\1 B now")
        self.assertEqual(tts.spoken_text("axb", {"a.b": "X"}), "axb")

    def test_bad_lexicon_exits_2(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write("[1, 2")
        self.addCleanup(os.unlink, f.name)
        code, _ = exit_code(tts.load_lexicon, f.name)
        self.assertEqual(code, 2)

    def test_default_style_fills_language(self):
        a = tts.parse_args(["in.txt", "out.wav", "--language", "bg-BG"])
        self.assertTrue(a.style.startswith("Light, bright, friendly and natural speaking voice of a native bg-BG"))
        self.assertNotIn("{language}", a.style)
        self.assertIn("native en-US speaker", tts.parse_args(["i", "o"]).style)

    def test_explicit_style_kept(self):
        self.assertEqual(tts.parse_args(["i", "o", "--style", "calm"]).style, "calm")


class GravesTest(unittest.TestCase):
    """Precomposed ѝ/ѐ (U+045D, U+0450) and capitals (U+040D, U+0400) go out as base letter + U+0300."""

    def test_lower_and_capital_letters_split(self):
        text, counts = tts.combining_graves("\u0432\u045d\u0434\u044f \u0450 \u040d \u0400")
        self.assertEqual(text, "\u0432\u0438\u0300\u0434\u044f \u0435\u0300 \u0418\u0300 \u0415\u0300")
        self.assertEqual(counts, {"\u045d": 1, "\u0450": 1, "\u040d": 1, "\u0400": 1})

    def test_short_i_and_combining_text_unchanged(self):
        for text in ("\u0439 \u0419 \u043c\u043e\u0439", "\u0432\u0438\u0300\u0434\u044f",
                     "\u0418\u043c\u043f\u043e\u0301\u0440\u0442"):
            self.assertEqual(tts.combining_graves(text), (text, {}))

    def test_counts_repeats(self):
        text, counts = tts.combining_graves("\u045d \u045d \u0450")
        self.assertEqual(text, "\u0438\u0300 \u0438\u0300 \u0435\u0300")
        self.assertEqual(counts, {"\u045d": 2, "\u0450": 1})
        self.assertIn("3 precomposed grave letter(s) (\u045d\u00d72, \u0450\u00d71)", tts.graves_note(counts))

    def test_lexicon_output_is_split_too(self):
        said, counts = tts.sent_text("go now", {"go": "\u0432\u045d\u0434\u044f"})
        self.assertEqual(said, "\u0432\u0438\u0300\u0434\u044f now")
        self.assertEqual(counts, {"\u045d": 1})

    def test_synth_takes_sends_split_text_and_logs_once(self):
        a = tts.parse_args(["i", "o", "--takes", "2", "--style", "calm"])
        bodies = []
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            tts.synth_takes(lambda b: bodies.append(b) or b"", a, "\u0432\u045d\u0434\u044f \u0439", {}, "interactions")
        self.assertEqual(len(bodies), 2)
        for b in bodies:
            self.assertEqual(b["input"][0]["content"][0]["text"], "\u0432\u0438\u0300\u0434\u044f \u0439")
        self.assertEqual(err.getvalue().count("precomposed grave"), 1)

    def test_takes_counted_after_the_split(self):
        a = tts.parse_args(["i", "o"])
        text = "\u0432\u045d " + "a" * (tts.SHORT_CHARS - 3)  # SHORT_CHARS precomposed, one more when split
        self.assertEqual(len(text), tts.SHORT_CHARS)
        bodies = []
        with contextlib.redirect_stderr(io.StringIO()):
            tts.synth_takes(lambda b: bodies.append(b) or b"", a, text, {}, "generate")
        self.assertEqual(len(bodies), 1)  # as the 46-char combining form

    def test_synth_takes_quiet_without_precomposed_letters(self):
        a = tts.parse_args(["i", "o", "--takes", "1"])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            tts.synth_takes(lambda b: b"", a, "\u0432\u0438\u0300\u0434\u044f", {}, "generate")
        self.assertEqual(err.getvalue(), "")


LOG_RE = re.compile(
    r"^(?P<out>\S+): backend=(gemini|vertex) model=\S+ location=\S+ voice=\S+ style=.{1,30}\u2026 "
    r"temperature=(-|-?[\d.]+) seed=(-|-?\d+)( takes \[((seed -?\d+|take \d+): (\d+ Hz|unvoiced)(, )?)+\] "
    r"kept (seed -?\d+|take \d+))? post=(-|trim|loudnorm-?[\d.]+|trim,loudnorm-?[\d.]+) "
    r"\d+\.\d\ds audio, \d+ chars, \d+\.\d{3}s/char, generated in \d+\.\ds$")


class LogAndMainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        mock.patch("time.sleep").start()
        self.addCleanup(mock.patch.stopall)

    def test_log_line_format(self):
        a = tts.parse_args(["i", "o"])
        line = tts.log_line("out.wav", "gemini", a, "global", " takes [seed 1: 121 Hz, seed 2: unvoiced] kept seed 1",
                            1.5, 20, 2.0)
        self.assertRegex(line, LOG_RE)
        self.assertIn("location=-", line)
        self.assertIn("kept seed 1 post=- 1.50s audio", line)
        self.assertIn("location=global", tts.log_line("o", "vertex", a, "global", "", 1.5, 20, 2.0))
        with_stress = tts.log_line("o", "gemini", a, "global", "", 1.5, 20, 2.0, "generate", "1 mark, cached")
        self.assertTrue(with_stress.endswith("generated in 2.0s, stress: 1 mark, cached"), with_stress)

    def test_empty_text_exits_2(self):
        src = self.tmp / "empty.txt"
        src.write_text("  \n", encoding="utf-8")
        with env(GEMINI_API_KEY=KEY):
            code, err = exit_code(tts.main, [str(src), str(self.tmp / "o.wav")])
        self.assertEqual(code, 2)
        self.assertIn("no text", err)

    @unittest.skipUnless(NUMPY, NO_NUMPY)
    def test_short_line_picks_take_nearest_voice_pitch(self):
        src = self.tmp / "line.txt"
        src.write_text("\u0418\u043c\u043f\u043e\u0440\u0442", encoding="utf-8")
        out = self.tmp / "line.wav"
        pitches = [240.0, 82.0, 122.0, 200.0, 90.0, 160.0]
        answers = {s: audio_answer(sine_pcm(hz, 0.5)) for s, hz in zip(range(1, 7), pitches, strict=True)}
        requests = []

        def urlopen(req, timeout=None):
            requests.append(req)
            return FakeResponse(json.dumps(answers[json.loads(req.data)["generationConfig"]["seed"]]).encode())

        stdout = io.StringIO()
        with env(GEMINI_API_KEY=KEY), mock.patch("urllib.request.urlopen", urlopen), \
                contextlib.redirect_stdout(stdout):
            tts.main([str(src), str(out), "--gemini-transport", "generate", "--lexicon", str(LEXICON_BG)])
        line = stdout.getvalue().strip()
        self.assertRegex(line, LOG_RE)
        self.assertIn("kept seed 3", line)
        self.assertIn("backend=gemini", line)
        self.assertNotIn(KEY, line)
        self.assertEqual(len(requests), 6)
        self.assertEqual(json.loads(requests[0].data)["contents"][0]["parts"][0]["text"], "\u0418\u043c\u043f\u043e\u0300\u0440\u0442")
        with wave.open(str(out)) as w:
            self.assertEqual((w.getframerate(), w.getnchannels(), w.getsampwidth()), (24000, 1, 2))

    @unittest.skipUnless(NUMPY, NO_NUMPY)
    def test_take_f0_measures_sine(self):
        self.assertAlmostEqual(tts.take_f0(sine_pcm(120.0)), 120.0, delta=3)
        self.assertIsNone(tts.take_f0(b"\0\0" * 24000))


class PostChainTest(unittest.TestCase):
    """--trim and --loudnorm: opt-in ffmpeg chain on the kept take, 48 kHz out, post= in the log."""

    TRIM = ("silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.04,areverse,"
            "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.08,areverse")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.src = self.tmp / "in.txt"
        mock.patch("time.sleep").start()
        self.addCleanup(mock.patch.stopall)

    def test_exact_filter_strings(self):
        self.assertEqual(tts.post_chain(True, 0), self.TRIM)
        self.assertEqual(tts.post_chain(False, -16.0), "loudnorm=I=-16:TP=-1.5:LRA=11")
        self.assertEqual(tts.post_chain(True, -16.0), self.TRIM + ",loudnorm=I=-16:TP=-1.5:LRA=11")
        self.assertEqual(tts.post_chain(False, -14.5), "loudnorm=I=-14.5:TP=-1.5:LRA=11")
        self.assertEqual(tts.post_chain(False, 0), "")

    def test_labels(self):
        self.assertEqual(tts.post_label(True, -16.0), "trim,loudnorm-16")
        self.assertEqual(tts.post_label(False, -16.0), "loudnorm-16")
        self.assertEqual(tts.post_label(True, 0), "trim")
        self.assertEqual(tts.post_label(False, 0), "-")

    def test_flags_parse_and_default_off(self):
        a = tts.parse_args(["i", "o"])
        self.assertEqual((a.trim, a.loudnorm), (False, 0))
        a = tts.parse_args(["i", "o", "--trim", "--loudnorm", "-16"])
        self.assertEqual((a.trim, a.loudnorm), (True, -16.0))
        self.assertFalse(hasattr(transcribe.parse_args(["a.wav"]), "trim"))

    def test_loudnorm_outside_ffmpeg_range_exits_2_before_any_request(self):
        for value in ("16", "-4", "-71", "nan", "inf"):
            rec = Recorder(interaction_answer(b"\0\0" * 240))
            with env(GEMINI_API_KEY=KEY), mock.patch("urllib.request.urlopen", rec):
                code, err = exit_code(tts.main, ["i.txt", "o.wav", "--loudnorm", value])
            self.assertEqual(code, 2, value)
            self.assertIn("from -70 to -5 LUFS", err)
            self.assertEqual(rec.requests, [], value)
        for value in ("-70", "-5", "-16", "0"):
            self.assertEqual(tts.parse_args(["i", "o", "--loudnorm", value]).loudnorm, float(value))

    def test_ffmpeg_command_forces_48k_mono(self):
        with mock.patch("subprocess.run") as run:
            run.return_value.stdout = b"\0\0"
            self.assertEqual(tts.post_process(b"\1\0", "loudnorm=I=-16:TP=-1.5:LRA=11"), b"\0\0")
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[cmd.index("-af") + 1:], ["loudnorm=I=-16:TP=-1.5:LRA=11", "-f", "s16le", "-ar", "48000",
                                                      "-ac", "1", "pipe:1"])
        self.assertEqual(cmd[cmd.index("-i") - 6:cmd.index("-i")], ["-f", "s16le", "-ar", "24000", "-ac", "1"])
        self.assertEqual(run.call_args.kwargs["input"], b"\1\0")

    @unittest.skipUnless(NUMPY, NO_NUMPY)
    def test_missing_ffmpeg_exits_2_before_any_request(self):
        self.src.write_text("A line long enough to get exactly one take from the picker.", encoding="utf-8")
        rec = Recorder(interaction_answer(b"\0\0" * 240))
        with env(GEMINI_API_KEY=KEY), mock.patch("urllib.request.urlopen", rec), \
                mock.patch.object(tts.shutil, "which", return_value=None):
            code, err = exit_code(tts.main, [str(self.src), str(self.tmp / "o.wav"), "--trim"])
        self.assertEqual(code, 2)
        self.assertIn("ffmpeg", err)
        self.assertEqual(rec.requests, [])

    @unittest.skipUnless(NUMPY, NO_NUMPY)
    def test_f0_is_picked_on_raw_takes_before_the_chain(self):
        self.src.write_text("Import", encoding="utf-8")
        takes = [sine_pcm(hz, 0.5) for hz in (240.0, 82.0, 122.0, 200.0, 90.0, 160.0)]
        answers = {s: audio_answer(pcm) for s, pcm in zip(range(1, 7), takes, strict=True)}

        def urlopen(req, timeout=None):
            return FakeResponse(json.dumps(answers[json.loads(req.data)["generationConfig"]["seed"]]).encode())

        seen = []

        def chain(pcm, af):
            seen.append((pcm, af))
            return b"\0\0" * 4800

        stdout = io.StringIO()
        with env(GEMINI_API_KEY=KEY), mock.patch("urllib.request.urlopen", urlopen), \
                mock.patch.object(tts.shutil, "which", return_value="/usr/bin/ffmpeg"), \
                mock.patch.object(tts, "post_process", chain), contextlib.redirect_stdout(stdout):
            tts.main([str(self.src), str(self.tmp / "o.wav"), "--gemini-transport", "generate",
                      "--trim", "--loudnorm", "-16"])
        line = stdout.getvalue().strip()
        self.assertEqual(seen, [(takes[2], self.TRIM + ",loudnorm=I=-16:TP=-1.5:LRA=11")])
        self.assertRegex(line, LOG_RE)
        self.assertIn("kept seed 3 post=trim,loudnorm-16 0.10s audio", line)
        with wave.open(str(self.tmp / "o.wav")) as w:
            self.assertEqual((w.getframerate(), w.getnchannels(), w.getnframes()), (48000, 1, 4800))

    @unittest.skipUnless(NUMPY and shutil.which("ffmpeg"), "needs numpy and ffmpeg for the post chain")
    def test_trim_and_loudnorm_write_48k_mono(self):
        self.src.write_text("A line long enough to get exactly one take from the picker.", encoding="utf-8")
        speech = b"\0\0" * 12000 + sine_pcm(150.0, 1.0, amp=0.1) + b"\0\0" * 24000
        rec = Recorder(interaction_answer(speech))
        stdout = io.StringIO()
        with env(GEMINI_API_KEY=KEY), mock.patch("urllib.request.urlopen", rec), contextlib.redirect_stdout(stdout), \
                contextlib.redirect_stderr(io.StringIO()):
            tts.main([str(self.src), str(self.tmp / "o.wav"), "--trim", "--loudnorm", "-16"])
        line = stdout.getvalue().strip()
        self.assertRegex(line, LOG_RE)
        self.assertIn(" post=trim,loudnorm-16 ", line)
        with wave.open(str(self.tmp / "o.wav")) as w:
            rate, channels, width, frames = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        self.assertEqual((rate, channels, width), (48000, 1, 2))
        # 0.5 s lead and 1 s tail of silence are cut to about 0.04 s and 0.08 s around the 1 s tone.
        self.assertTrue(1.0 <= frames / rate <= 1.3, frames / rate)

    @unittest.skipUnless(NUMPY, NO_NUMPY)
    def test_without_flags_output_stays_24k_and_post_is_dash(self):
        self.src.write_text("A line long enough to get exactly one take from the picker.", encoding="utf-8")
        rec = Recorder(interaction_answer(b"\0\0" * 240))
        stdout = io.StringIO()
        with env(GEMINI_API_KEY=KEY), mock.patch("urllib.request.urlopen", rec), contextlib.redirect_stdout(stdout), \
                mock.patch.object(tts, "post_process") as chain, contextlib.redirect_stderr(io.StringIO()):
            tts.main([str(self.src), str(self.tmp / "o.wav")])
        chain.assert_not_called()
        self.assertIn(" post=- 0.01s audio", stdout.getvalue())
        with wave.open(str(self.tmp / "o.wav")) as w:
            self.assertEqual(w.getframerate(), 24000)


class TranscribeTest(unittest.TestCase):
    def test_body_has_inline_wav_and_language_prompt(self):
        body = transcribe.request_body(b"RIFF", "bg-BG")
        parts = body["contents"][0]["parts"]
        self.assertIn("bg-BG", parts[0]["text"])
        self.assertIn("word by word", parts[0]["text"])
        self.assertEqual(parts[1]["inline_data"]["mime_type"], "audio/wav")
        self.assertEqual(base64.b64decode(parts[1]["inline_data"]["data"]), b"RIFF")
        self.assertEqual(body["generationConfig"], {"temperature": 0})

    @unittest.skipUnless(NUMPY and shutil.which("ffmpeg"), "needs numpy and ffmpeg to resample a 48 kHz wav")
    def test_48k_wav_is_measured_at_its_own_rate(self):
        wav = Path(tempfile.mkdtemp()) / "c1b.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(48000)
            w.writeframes(sine_pcm(200.0, rate=48000))
        rec = Recorder({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})
        stdout = io.StringIO()
        with env(GEMINI_API_KEY=KEY), mock.patch("urllib.request.urlopen", rec), contextlib.redirect_stdout(stdout):
            transcribe.main(["--backend", "gemini", str(wav)])
        f0 = float(re.search(r"f0=(\d+) Hz", stdout.getvalue()).group(1))
        self.assertAlmostEqual(f0, 200.0, delta=5)

    def test_semitones_omitted_without_reference(self):
        self.assertEqual(transcribe.pitch_field(120.0, None), "f0=120 Hz")
        self.assertEqual(transcribe.pitch_field(240.0, 120.0), "f0=240 Hz (+12.0 st)")
        self.assertEqual(transcribe.pitch_field(None, 120.0), "f0=unvoiced")

    def test_defaults(self):
        a = transcribe.parse_args(["a.wav"])
        self.assertEqual((a.model, a.voice, a.backend), ("gemini-2.5-pro", "Algieba", "auto"))

    @unittest.skipUnless(NUMPY, NO_NUMPY)
    def test_prints_pitch_tail_and_transcript(self):
        tmp = Path(tempfile.mkdtemp())
        wav = tmp / "c1a.wav"
        tts.write_wav(wav, sine_pcm(240.0))
        rec = Recorder({"candidates": [{"content": {"parts": [{"text": " hello there \n"}]}}]})
        stdout = io.StringIO()
        with env(GEMINI_API_KEY=KEY), mock.patch("urllib.request.urlopen", rec), contextlib.redirect_stdout(stdout):
            transcribe.main(["--backend", "gemini", "--target-f0", "120", str(wav)])
        self.assertRegex(stdout.getvalue().strip(), r"^c1a: f0=2\d\d Hz \(\+1\d\.\d st\) tail=-?\d+ dB \| hello there$")
        self.assertEqual(rec.requests[0].get_header("X-goog-api-key"), KEY)
        self.assertNotIn(KEY, rec.requests[0].full_url)
        self.assertNotIn("labels", json.loads(rec.requests[0].data))  # the Gemini API refuses them

    @unittest.skipUnless(NUMPY, NO_NUMPY)
    def test_a_vertex_transcription_carries_the_cost_labels(self):
        wav = Path(tempfile.mkdtemp()) / "c1a.wav"
        tts.write_wav(wav, sine_pcm(240.0))
        rec = Recorder({"candidates": [{"content": {"parts": [{"text": "hello"}]}}]})
        with env(), vertex_login(), mock.patch("urllib.request.urlopen", rec), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            transcribe.main(["--backend", "vertex", "--project", "p", str(wav)])
        self.assertEqual(json.loads(rec.requests[0].data), {"labels": LABELS,
                                                            **transcribe.request_body(wav.read_bytes(), "en-US")})



class GravesNoteOnlyWhenSent(unittest.TestCase):
    """The helpers that build keys print nothing; synth_takes, which sends the line, notes it once per line."""

    def test_helpers_print_nothing(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            tts.combining_graves("\u0432\u045d\u0434\u044f")
            tts.sent_text("\u0432\u045d\u0434\u044f \u0450", {})
        self.assertEqual(out.getvalue() + err.getvalue(), "")

    def test_one_note_per_sent_line(self):
        a = tts.parse_args(["i", "o", "--takes", "3"])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            for line in ("\u0432\u045d\u0434\u044f", "\u0442\u0435\u0437\u0438 \u0450 \u045d"):
                tts.synth_takes(lambda b: b"", a, line, {}, "generate")
        notes = [x for x in err.getvalue().splitlines() if "precomposed grave" in x]
        self.assertEqual(notes, ["note: 1 precomposed grave letter(s) (\u045d\u00d71) sent as base letter + U+0300",
                                 "note: 2 precomposed grave letter(s) (\u045d\u00d71, \u0450\u00d71) sent as base "
                                 "letter + U+0300"])



GRAVE = "̀"
BG_LINE = "Тази пара е гореща."  # This steam is hot.
NO_SERVER = ("bg-stress: no server known: set BG_STRESS_URL (and BG_STRESS_API_KEY), or install the bg-stress "
             "plugin, or set BG_STRESS_CLIENT to its stress.py")
CHECK = {"word": "пара", "source": "homograph", "conf": 0.52, "why": "conf"}


def fake_marks(text):
    """What the stub server does: U+0300 after the first vowel of every unmarked word of two or more vowels."""
    vowels = "аеиоуъюяАЕИОУЪЮЯ"

    def mark(m):
        w = m.group(0)
        if GRAVE in w or sum(c in vowels for c in w) < 2:
            return w
        i = next(i for i, c in enumerate(w) if c in vowels)
        return w[:i + 1] + GRAVE + w[i + 1:]
    return re.sub(r"[\ẁ́]+", mark, text)


class FakeStresser:
    """Stands in for bg_stress.Stresser: records what it is asked to stress and where its cache is."""

    made = []
    source_name = "bg-stress"

    def __init__(self, cache_dir, *, write=True, network=True):
        self.cache_dir, self.texts = cache_dir, []
        self.hits = self.calls = 0
        FakeStresser.made.append(self)

    def stress(self, text_in):
        self.texts.append(text_in)
        self.calls += 1
        return fake_marks(text_in)

    def checks(self, text_in):
        return [dict(CHECK)]


@unittest.skipUnless(NUMPY, NO_NUMPY)
class BulgarianStressTest(unittest.TestCase):
    """In tts.py: bg-stress before every Bulgarian TTS request; the bg_stress client is mocked, no network."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.src = self.tmp / "in.txt"
        self.out = self.tmp / "o.wav"
        FakeStresser.made = []
        mock.patch("time.sleep").start()
        self.addCleanup(mock.patch.stopall)

    def run_main(self, text, *args, stresser=FakeStresser):
        """Runs tts.main on text with the generate transport; returns (code, sent texts, stderr, rec)."""
        self.src.write_text(text, encoding="utf-8")
        rec = Recorder(audio_answer(b"\0\0" * 240))
        stderr = io.StringIO()
        self.stdout = io.StringIO()
        code = None
        with env(GEMINI_API_KEY=KEY, BG_STRESS_URL="http://127.0.0.1:9", BG_STRESS_CLIENT=str(self.tmp / "none.py")), \
                mock.patch.object(tts.bg_stress, "Stresser", stresser), mock.patch("urllib.request.urlopen", rec), \
                contextlib.redirect_stdout(self.stdout), contextlib.redirect_stderr(stderr):
            try:
                tts.main([str(self.src), str(self.out), "--gemini-transport", "generate", "--takes", "1", *args])
            except SystemExit as e:
                code = e.code
        sent = [json.loads(r.data)["contents"][0]["parts"][0]["text"] for r in rec.requests]
        return code, sent, stderr.getvalue(), rec

    def test_bg_line_is_stressed_before_the_request(self):
        code, sent, err, _ = self.run_main(BG_LINE, "--language", "bg-BG")
        self.assertIsNone(code)
        self.assertEqual(sent, [fake_marks(BG_LINE)])
        self.assertIn("па" + GRAVE + "ра", sent[0])
        self.assertEqual(len(FakeStresser.made), 1)
        self.assertEqual(FakeStresser.made[0].texts, [BG_LINE])
        self.assertEqual(FakeStresser.made[0].cache_dir, self.tmp / ".stress")
        self.assertIn("check: пара (homograph, conf 0.52)", err)

    def test_lexicon_split_and_acute_come_before_stress(self):
        text = "Регистри и не́що ѝ"
        code, sent, _, _ = self.run_main(text, "--language", "bg", "--lexicon", str(LEXICON_BG),
                                         "--stress-cache", str(self.tmp / "sc"))
        self.assertIsNone(code)
        asked = FakeStresser.made[0].texts[0]
        self.assertEqual(asked, "Регѝстри и "
                                "нѐщо ѝ")
        self.assertNotIn("́", sent[0])
        self.assertNotIn("ѝ", sent[0])
        self.assertEqual(FakeStresser.made[0].cache_dir, self.tmp / "sc")

    def test_en_us_line_is_untouched(self):
        never = mock.Mock(side_effect=AssertionError("no Stresser for en-US"))
        code, sent, err, _ = self.run_main(BG_LINE, stresser=never)
        self.assertIsNone(code)
        self.assertEqual(sent, [BG_LINE])
        never.assert_not_called()
        self.assertNotIn("check:", err)

    def test_no_stress_sends_the_050_text(self):
        text = "Импорт на не́що ѝ"
        never = mock.Mock(side_effect=AssertionError("no Stresser with --no-stress"))
        code, sent, err, _ = self.run_main(text, "--language", "bg-BG", "--no-stress", "--lexicon", str(LEXICON_BG),
                                           stresser=never)
        self.assertIsNone(code)
        spoken, _ = tts.load_lexicon(str(LEXICON_BG))
        self.assertEqual(sent, [tts.sent_text(text, spoken)[0]])
        self.assertIn("́", sent[0])  # no ACUTE -> GRAVE with stress off
        never.assert_not_called()
        self.assertIn("warning: --no-stress: this Bulgarian line goes to the voice without automatic stress marks", err)

    def test_prepared_skips_lexicon_and_stress(self):
        never = mock.Mock(side_effect=AssertionError("no Stresser with --prepared"))
        text = "Импорт па̀ра ѝ"
        code, sent, err, _ = self.run_main(text, "--language", "bg-BG", "--prepared", "--lexicon", str(LEXICON_BG),
                                           "--no-stress", stresser=never)
        self.assertIsNone(code)
        self.assertEqual(sent, [tts.combining_graves(text)[0]])  # Импорт stays: no lexicon spelling
        never.assert_not_called()
        self.assertIn(tts.NO_STRESS_WARNING, err)  # build.py's opt-out: voiced, loud
        marked = fake_marks(BG_LINE)
        code, sent, err, _ = self.run_main(marked, "--language", "bg-BG", "--prepared", stresser=never)
        self.assertEqual(sent, [marked])
        self.assertNotIn("--prepared", err)

    def test_prepared_refuses_an_unstressed_bulgarian_line(self):
        """--prepared with a Bulgarian word of two vowels and no mark exits 2 before any TTS request."""
        never = mock.Mock(side_effect=AssertionError("no Stresser with --prepared"))
        code, sent, err, rec = self.run_main("Импорт па̀ра", "--language", "bg-BG", "--prepared", stresser=never)
        self.assertEqual(code, 2)
        self.assertEqual(rec.requests, [])
        self.assertIn(f"error: {tts.PREPARED_REFUSED}", err)
        self.assertIn("--no-stress", tts.PREPARED_REFUSED)
        self.assertFalse(self.out.exists())
        code, sent, _, _ = self.run_main("Импорт", "--prepared", stresser=never)   # en-US: no guard
        self.assertIsNone(code)
        self.assertEqual(sent, ["Импорт"])

    def test_missing_server_is_a_hard_error_before_any_tts_request(self):
        settings = mock.Mock(side_effect=tts.bg_stress.StressError(NO_SERVER))
        with mock.patch.object(tts.bg_stress, "settings", settings):
            code, sent, err, rec = self.run_main(BG_LINE, "--language", "bg-BG", stresser=tts.bg_stress.Stresser)
        self.assertEqual(code, 2)
        self.assertEqual(rec.requests, [])
        self.assertIn(f"error: {NO_SERVER}; or pass --no-stress to voice this line without stress marks", err)
        self.assertFalse(self.out.exists())

    def test_check_words_printed_on_a_cache_hit(self):
        cache = self.tmp / ".stress"
        cache.mkdir()
        entry = {"version": tts.bg_stress.STRESS_CACHE_VERSION, "mark": "grave", "in": BG_LINE,
                 "out": fake_marks(BG_LINE), "check": [CHECK], "at": "2026-10-29T00:00:00Z"}
        (cache / f"{tts.bg_stress.cache_name(BG_LINE)}.json").write_text(json.dumps(entry, ensure_ascii=False),
                                                                          encoding="utf-8")
        settings = mock.Mock(side_effect=AssertionError("a cache hit asks no server"))
        with mock.patch.object(tts.bg_stress, "settings", settings):
            code, sent, err, _ = self.run_main(BG_LINE, "--language", "bg-BG", stresser=tts.bg_stress.Stresser)
        self.assertIsNone(code)
        settings.assert_not_called()
        self.assertEqual(sent, [fake_marks(BG_LINE)])
        self.assertIn("check: пара (homograph, conf 0.52)", err)

    def log(self):
        """The log line main printed in the last run_main."""
        return self.stdout.getvalue().strip().splitlines()[-1]

    def test_log_line_says_stress_marks_and_how(self):
        """The log line says whether the line went through bg-stress and how many marks it got."""
        n = fake_marks(BG_LINE).count(GRAVE)
        self.run_main(BG_LINE, "--language", "bg-BG")
        self.assertTrue(self.log().endswith(f", stress: {n} marks, bg-stress"), self.log())
        self.run_main(BG_LINE, "--language", "bg-BG", "--no-stress")
        self.assertTrue(self.log().endswith(", stress: off (--no-stress)"), self.log())
        self.run_main(fake_marks(BG_LINE), "--language", "bg-BG", "--prepared")
        self.assertTrue(self.log().endswith(f", stress: {n} marks, prepared"), self.log())
        self.run_main(BG_LINE)                                    # en-US: no stress field, the 0.5.0 line
        self.assertRegex(self.log(), LOG_RE)

    def test_log_line_says_cached(self):
        cache = self.tmp / ".stress"
        cache.mkdir()
        entry = {"version": tts.bg_stress.STRESS_CACHE_VERSION, "mark": "grave", "in": BG_LINE,
                 "out": fake_marks(BG_LINE), "check": [], "at": "2026-10-29T00:00:00Z"}
        (cache / f"{tts.bg_stress.cache_name(BG_LINE)}.json").write_text(json.dumps(entry, ensure_ascii=False),
                                                                          encoding="utf-8")
        self.run_main(BG_LINE, "--language", "bg-BG", stresser=tts.bg_stress.Stresser)
        self.assertTrue(self.log().endswith(f", stress: {fake_marks(BG_LINE).count(GRAVE)} marks, cached"), self.log())

    def test_prepared_flag_is_hidden_from_help(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            tts.parse_args(["--help"])
        self.assertNotIn("--prepared", out.getvalue())
        self.assertIn("--no-stress", out.getvalue())
        self.assertIn("--stress-cache", out.getvalue())


if __name__ == "__main__":
    unittest.main()
