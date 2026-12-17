#!/usr/bin/env python3
"""Tests for the bgm-stress source of plugins/narrated-video/shared/scripts/bg_stress.py (stress_clients.py) and for the
word-by-word mark transfer of stress_marks.py.

No model runs: the bgm-stress client is a fake stress.py that answers like `stress.py --json`. The fixtures and the
Base class (no server, no client by default) come from test_narrated_video_stress.py.

Run:  python3 tests/test_narrated_video_bgm.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_narrated_video_stress import GRAVE, PLUGIN, Base, bg_stress  # noqa: E402  (after the sys.path insert)
from narrated_stress_stub import StressStub, stub_mark  # noqa: E402  (after the sys.path insert)
import stress_clients  # noqa: E402  (on sys.path through test_narrated_video_stress)


FAKE_BGM = '''"""A fake bgm-stress client: marks like the stub server, one unsure word."""
import json, sys
sys.path.insert(0, {tests!r})
from narrated_stress_stub import stub_mark
if sys.argv[1:] != ["--json"]:
    sys.exit("expected --json, got " + repr(sys.argv[1:]))
text = sys.stdin.read()
{extra}
print(json.dumps({{"text": stub_mark(text), "words": [
    {{"word": "пара", "idx": 0, "source": "model", "conf": 0.55}},
    {{"word": "гореща", "idx": 1, "source": "model", "conf": 0.99}}]}}, ensure_ascii=False))
'''


class BgmSource(Base):
    """No bg-stress server: the bgm-stress plugin's stress.py --json gives the marks."""

    LINE = "Тази пара е гореща."

    def fake_bgm(self, extra: str = "", rel: str = "bgm/stress.py") -> Path:
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(FAKE_BGM.format(tests=str(Path(__file__).resolve().parent), extra=extra), encoding="utf-8")
        return path

    def no_server(self):
        os.environ.pop("BG_STRESS_URL")

    def test_the_bgm_client_marks_and_caches_with_its_source(self):
        self.no_server()
        os.environ["BGM_STRESS_CLIENT"] = str(self.fake_bgm())
        stresser = bg_stress.Stresser(self.cache)
        self.assertEqual(stresser.stress(self.LINE), stub_mark(self.LINE))
        self.assertEqual(stresser.calls, 1)
        entry = json.loads(next(self.cache.glob("*.json")).read_text(encoding="utf-8"))
        self.assertEqual(entry["source"], "bgm-stress")
        self.assertEqual(stresser.source_name, "bgm-stress")
        self.assertEqual([c["word"] for c in stresser.checks(self.LINE)], ["пара"])
        again = bg_stress.Stresser(self.cache)
        self.assertEqual(again.stress(self.LINE), stub_mark(self.LINE))
        self.assertEqual((again.hits, again.calls), (1, 0))

    def test_an_installed_bgm_plugin_is_found(self):
        self.no_server()
        os.environ.pop("BGM_STRESS_CLIENT")
        install = self.tmp / "cache" / "bgm-stress" / "0.1.0"
        client = self.fake_bgm(rel="cache/bgm-stress/0.1.0/" + stress_clients.BGM_CLIENT_REL)
        conf = self.tmp / "config"
        (conf / "plugins").mkdir(parents=True)
        (conf / "plugins" / "installed_plugins.json").write_text(json.dumps({"plugins": {
            "bgm-stress@m": [{"installPath": str(install)}]}}), encoding="utf-8")
        os.environ["CLAUDE_CONFIG_DIR"] = str(conf)
        self.assertEqual(stress_clients.find_bgm_client(), client)

    def test_the_sibling_checkout_is_found(self):
        os.environ.pop("BGM_STRESS_CLIENT")
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.tmp / "no-config")
        sibling = PLUGIN.parent / "bgm-stress" / stress_clients.BGM_CLIENT_REL
        self.assertEqual(stress_clients.find_bgm_client(), sibling if sibling.is_file() else None)

    def test_a_server_url_wins_over_bgm(self):
        stub = self.stub()
        os.environ["BGM_STRESS_CLIENT"] = str(self.fake_bgm(extra='sys.exit("bgm must not run")'))
        stresser = bg_stress.Stresser(self.cache)
        self.assertEqual(stresser.stress(self.LINE), stub_mark(self.LINE))
        self.assertEqual(len(stub.requests), 1)
        entry = json.loads(next(self.cache.glob("*.json")).read_text(encoding="utf-8"))
        self.assertEqual(entry["source"], "server")
        self.assertEqual(stresser.source_name, "bg-stress")

    def test_the_bg_stress_plugin_wins_over_bgm(self):
        stub = StressStub().start()
        self.addCleanup(stub.stop)
        self.no_server()
        os.environ["BG_STRESS_CLIENT"] = str(self.fake_client(url=stub.url))
        os.environ["BGM_STRESS_CLIENT"] = str(self.fake_bgm(extra='sys.exit("bgm must not run")'))
        self.assertEqual(bg_stress.Stresser(self.cache).stress(self.LINE), stub_mark(self.LINE))
        self.assertEqual(len(stub.requests), 1)

    def test_a_failing_bgm_client_is_a_stress_error_with_its_reason(self):
        self.no_server()
        os.environ["BGM_STRESS_CLIENT"] = str(self.fake_bgm(extra='sys.stderr.write("no uv here\\n"); sys.exit(2)'))
        with self.assertRaises(bg_stress.StressError) as cm:
            bg_stress.Stresser(self.cache).stress(self.LINE)
        self.assertIn("bgm-stress", str(cm.exception))
        self.assertIn("no uv here", str(cm.exception))
        self.assertEqual(list(self.cache.glob("*.json")), [])

    def test_a_bgm_answer_of_the_wrong_shape_is_a_stress_error_and_not_cached(self):
        self.no_server()
        for answer in ("{}", '{"text": ""}', '{"text": "x"}', '{"text": "x", "words": {}}',
                       '{"text": "x", "words": [null]}', '{"text": "x", "words": [{"idx": 0}]}'):
            with self.subTest(answer=answer):
                self.assert_refused_and_not_cached(answer)

    def assert_refused_and_not_cached(self, answer: str):
        os.environ["BGM_STRESS_CLIENT"] = str(self.fake_bgm(extra=f"print({answer!r}); sys.exit(0)"))
        with self.assertRaises(bg_stress.StressError):
            bg_stress.Stresser(self.cache).stress(self.LINE)
        self.assertEqual(list(self.cache.glob("*.json")), [])

    def test_the_outer_timeout_outlasts_the_client_own(self):
        spec = importlib.util.spec_from_file_location("bgm_client", PLUGIN.parent / "bgm-stress" / stress_clients.BGM_CLIENT_REL)
        client = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(client)
        self.assertGreater(stress_clients.BGM_TIMEOUT, client.TIMEOUT)


class KeepGivenAcrossRewrites(unittest.TestCase):
    """The model may write numbers as words: the author's marks are put back word by word."""

    def test_marks_survive_a_number_written_as_words(self):
        given = f"Се{GRAVE}вероизто{GRAVE}к в 7 часа."
        model = f"Североѝзток в се{GRAVE}дем часа{GRAVE}.".replace("ѝ", "и" + GRAVE)
        self.assertEqual(bg_stress.keep_given(given, model), f"Се{GRAVE}вероизто{GRAVE}к в се{GRAVE}дем часа{GRAVE}.")

    def test_a_word_the_model_also_wrote_for_a_number_keeps_the_model_marks(self):
        given = f"7 „Седе{GRAVE}м“"
        model = f"се{GRAVE}дем „Седе{GRAVE}м“"
        self.assertEqual(bg_stress.keep_given(given, model), model)

    def test_only_the_marks_move_the_case_of_the_output_stays(self):
        self.assertEqual(bg_stress.keep_given(f"па{GRAVE}рата 5", f"Парата̀ пет"), f"Па{GRAVE}рата пет")

    def test_repeated_words_pair_by_their_order(self):
        given = f"Се{GRAVE}вероизто{GRAVE}к 7, юг 5. Североизток, юг."
        model = f"Северои{GRAVE}зток се{GRAVE}дем, юг пет. Северои{GRAVE}зток, юг."
        self.assertEqual(bg_stress.keep_given(given, model),
                         f"Се{GRAVE}вероизто{GRAVE}к се{GRAVE}дем, юг пет. Северои{GRAVE}зток, юг.")

    def test_an_unmarked_word_keeps_the_model_marks(self):
        given = "Тази пара е за 2 души."
        model = f"Та{GRAVE}зи па{GRAVE}ра е за два̀ ду{GRAVE}ши."
        self.assertEqual(bg_stress.keep_given(given, model), model)

    def test_same_text_path_is_unchanged(self):
        given = f"сѐ и па{GRAVE}ра"
        self.assertEqual(bg_stress.keep_given(bg_stress._normal(given), f"се и пара{GRAVE}"),
                         f"се{GRAVE} и па{GRAVE}ра")


if __name__ == "__main__":
    unittest.main()
