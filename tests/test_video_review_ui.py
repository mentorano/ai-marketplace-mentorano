#!/usr/bin/env python3
"""video-review web UI: the pure logic in app/lib.js, tested by app/lib.test.mjs (node:test).

Also checks the app is a plain static folder: package.json marks ES modules, index.html loads
only local files (no CDN, no build step). Skips the node run when node is not on PATH.

PageTests drive the real page in headless Chromium (Playwright from PLAYWRIGHT_DIR, a node_modules
parent) over serve.py on a free port in 8961-8969 and a 4 s ffmpeg clip; skipped without node,
ffmpeg or Playwright.

Run:  PLAYWRIGHT_DIR=<folder with node_modules/playwright> python3 tests/test_video_review_ui.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "plugins" / "narrated-video" / "skills" / "video-review" / "app"
SCRIPTS = APP.parent / "scripts"
NODE = shutil.which("node")
FFMPEG = shutil.which("ffmpeg")
PORTS = range(8961, 8970)  # never serve.py's default 8765


def have_playwright():
    pw_dir = os.environ.get("PLAYWRIGHT_DIR")
    if not (NODE and FFMPEG and pw_dir):
        return False
    r = subprocess.run([NODE, "-e", "require.resolve('playwright', {paths: [process.argv[1]]})", pw_dir],
                       capture_output=True)
    return r.returncode == 0


HAVE_PLAYWRIGHT = have_playwright()


class StaticApp(unittest.TestCase):
    def test_package_json_marks_es_modules(self):
        self.assertEqual(json.loads((APP / "package.json").read_text())["type"], "module")

    def test_index_loads_only_local_files(self):
        html = (APP / "index.html").read_text()
        refs = re.findall(r'(?:src|href)="([^"]+)"', html)
        self.assertTrue(refs)
        for ref in refs:
            self.assertTrue(ref.startswith("/app/"), ref)
            self.assertTrue((APP / ref[len("/app/"):]).is_file(), ref)

    def test_every_element_app_js_looks_up_is_in_index(self):
        # segment mode ("Parts") adds its own player and panel; a renamed id would fail only in the browser
        app_js = (APP / "app.js").read_text()
        ids = set(re.findall(r'\bid="([^"]+)"', (APP / "index.html").read_text()))
        ids |= set(re.findall(r'\bid: "([^"]+)"', app_js))  # elements app.js builds itself (the lanes)
        used = set(re.findall(r'\$\("([^"]+)"\)', app_js))
        self.assertIn("seg-mode", used)
        self.assertEqual(used - ids, set())

    def test_no_network_urls_in_the_app(self):
        for path in APP.iterdir():
            if path.suffix in (".js", ".html", ".css"):
                self.assertNotRegex(path.read_text(), r"https?://", path.name)


@unittest.skipUnless(NODE, "node is not on PATH")
class LibTests(unittest.TestCase):
    def test_node_test_passes(self):
        proc = subprocess.run([NODE, "--test", "lib.test.mjs"], cwd=APP, capture_output=True, text=True,
                              timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


# Drives the page; prints one JSON line. argv: base URL. Keys go to the page with the focus on <body>.
DRIVER = r"""
const { chromium } = require(require.resolve('playwright', { paths: [process.env.PLAYWRIGHT_DIR] }));
(async () => {
  const out = {};
  const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || undefined });
  try {
    const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
    await page.goto(process.argv[2]);
    await page.waitForSelector('.item');
    await page.waitForFunction(() => document.getElementById('video').readyState >= 1);
    await page.$eval('#video', (v) => { v.currentTime = 1; });
    await page.waitForFunction(() => Math.abs(document.getElementById('video').currentTime - 1) < 0.01);
    await page.evaluate(() => document.activeElement && document.activeElement.blur());
    const focusId = () => page.evaluate(() => (document.activeElement && document.activeElement.id) || '');
    const text = () => page.$eval('#form-text', (t) => t.value);
    const anchor = () => page.$eval('#form-anchor', (n) => n.textContent);
    // i, then the keys of the documented flow, then o: none of them is typed into the comment
    await page.keyboard.press('i');
    out.formShownAfterI = await page.$eval('#form', (f) => !f.hidden);
    out.focusAfterI = await focusId();
    await page.keyboard.press('.');
    await page.keyboard.press('.');
    await page.keyboard.press(',');
    await page.keyboard.press('.');
    out.timeAfterSteps = await page.$eval('#video', (v) => v.currentTime);
    await page.keyboard.press('o');
    out.textAfterO = await text();
    out.anchorAfterO = await anchor();
    // typing in the box still works, letters included
    await page.click('#form-text');
    await page.keyboard.type('io .');
    out.typed = await text();
    out.anchorAfterTyping = await anchor();
    await page.keyboard.press('Escape');
    out.formShownAfterEsc = await page.$eval('#form', (f) => !f.hidden);
    // the element panel of an item with no meta lines, before and while commenting on it
    await page.click('.item');
    out.infoSelected = await page.$eval('#item-info', (n) => n.textContent);
    await page.click('#item-info button');
    out.infoCommenting = await page.$eval('#item-info', (n) => n.textContent);
    out.focusAfterElementComment = await focusId();
    // a focused checkbox, then i: the space after it plays the video, the box stays as it was
    await page.keyboard.press('Escape');
    await page.$eval('#video', (v) => { v.pause(); });
    await page.click('#filter-closed');
    out.checkedBeforeI = await page.$eval('#filter-closed', (c) => c.checked);
    await page.keyboard.press('i');
    out.focusAfterCheckboxI = await focusId();
    await page.keyboard.press(' ');
    await page.waitForFunction(() => !document.getElementById('video').paused, null, { timeout: 3000 }).catch(() => {});
    out.playsAfterCheckboxI = await page.$eval('#video', (v) => !v.paused);
    out.checkedAfterSpace = await page.$eval('#filter-closed', (c) => c.checked);
    out.textAfterCheckboxI = await text();
  } finally {
    await browser.close();
  }
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


@unittest.skipUnless(HAVE_PLAYWRIGHT, "node, ffmpeg or Playwright (PLAYWRIGHT_DIR) missing")
class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(SCRIPTS))
        import review  # noqa: E402  (serve.py's own sibling, found by the path above)
        import review_manifest  # noqa: E402
        import serve  # noqa: E402
        cls.tmp = tempfile.TemporaryDirectory()
        folder = Path(cls.tmp.name)
        video = folder / "pitch.mp4"
        subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=30", "-t", "4",
                        "-pix_fmt", "yuv420p", "-c:v", "libx264", str(video)], check=True, timeout=60)
        (folder / "pitch.json").write_text("{}", encoding="utf-8")
        review_manifest.write(folder / "pitch.manifest.json", {
            "format": "narrated-video-manifest", "version": 1, "skill": "pitch-video", "video": "pitch.mp4",
            "duration": 4.0, "width": 320, "height": 180, "fps": 30,
            "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "inputs": [{"role": "storyboard", "path": "pitch.json"}],
            "rebuild": {"cwd": ".", "env": {}, "commands": ["python3 build.py build pitch.json"]},
            # no say, voice or parent: the element panel has no meta line
            "tracks": [{"id": "narration", "kind": "narration", "label": "Narration", "timing": "exact",
                        "items": [{"id": "seg-0.s0", "a": 0.5, "b": 3.0, "text": "What the voice says",
                                   "ref": {"file": "pitch.json", "path": "segments[0].say[0]"}}]}],
        })
        review_path = review.open_review(video, False, create=True)
        cls.server = None
        for port in PORTS:  # not make_server: it would try up to port+10, past the range the tests may use
            try:
                cls.server = serve.Server(("127.0.0.1", port), review_path, APP, True)
                break
            except OSError:
                continue
        if cls.server is None:
            cls.tmp.cleanup()
            raise unittest.SkipTest("no free port in 8961-8969")
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        driver = folder / "driver.cjs"
        driver.write_text(DRIVER, encoding="utf-8")
        base = f"http://127.0.0.1:{cls.server.server_address[1]}/"
        proc = subprocess.run([NODE, str(driver), base], capture_output=True, text=True, timeout=120)
        cls.run_error = None if proc.returncode == 0 else proc.stdout + proc.stderr
        cls.out = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.returncode == 0 else {}

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        self.assertIsNone(self.run_error)

    def test_i_opens_the_range_without_taking_the_keys(self):
        out = self.out
        self.assertTrue(out["formShownAfterI"])
        self.assertNotEqual(out["focusAfterI"], "form-text")
        self.assertAlmostEqual(out["timeAfterSteps"], 1 + 2 / 30, delta=0.01)  # . . , . moved the player
        self.assertEqual(out["textAfterO"], "")
        self.assertNotIn("out –", out["anchorAfterO"])
        self.assertRegex(out["anchorAfterO"], r"^0:01\.000 – 0:01\.0\d\d$")

    def test_typing_in_the_box_still_types_every_key(self):  # the typing guard is untouched
        self.assertEqual(self.out["typed"], "io .")
        self.assertEqual(self.out["anchorAfterTyping"], self.out["anchorAfterO"])
        self.assertFalse(self.out["formShownAfterEsc"])

    def test_element_panel_has_no_null_text(self):
        self.assertIn("What the voice says", self.out["infoSelected"])
        self.assertNotIn("null", self.out["infoSelected"])
        self.assertIn("What the voice says", self.out["infoCommenting"])
        self.assertNotIn("null", self.out["infoCommenting"])
        self.assertEqual(self.out["focusAfterElementComment"], "form-text")  # a comment button still focuses

    def test_space_after_i_plays_even_from_a_focused_checkbox(self):
        out = self.out
        self.assertTrue(out["checkedBeforeI"])
        self.assertNotIn(out["focusAfterCheckboxI"], ("filter-closed", "form-text"))
        self.assertTrue(out["playsAfterCheckboxI"])
        self.assertTrue(out["checkedAfterSpace"])  # the space did not untick it
        self.assertEqual(out["textAfterCheckboxI"], "")


if __name__ == "__main__":
    unittest.main()
