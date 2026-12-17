#!/usr/bin/env python3
"""pitch-video render_scene.cjs: a scene loads only local files. A request outside file:/data:/blob: is aborted and a
missing local file is noted; either fails the render with exit 1 and leaves no mp4. The unit part needs node; the
render part needs Playwright (PLAYWRIGHT_DIR, the cwd or next to the scripts) and ffmpeg, and skips without them.

Run:  python3 tests/test_pitch_video_render_scene.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "plugins" / "narrated-video" / "skills" / "pitch-video" / "scripts"
SCRIPT = SCRIPTS / "render_scene.cjs"
HAVE_NODE = bool(shutil.which("node"))


def have_playwright() -> bool:
    if not HAVE_NODE or not shutil.which("ffmpeg"):
        return False
    paths = [p for p in (os.environ.get("PLAYWRIGHT_DIR"), os.getcwd(), str(SCRIPTS)) if p]
    js = f"require.resolve('playwright', {{paths: {json.dumps(paths)}}})"
    return subprocess.run(["node", "-e", js], capture_output=True).returncode == 0


SCENE = """<!doctype html><html><body style="margin:0;background:#123">{extra}
<div id="b" style="width:100px;height:100px;background:#fc0"></div>
<script>window.__seek = t => {{ document.getElementById('b').style.marginLeft = (t * 100) + 'px'; }};
window.__ready = true;</script></body></html>"""


@unittest.skipUnless(HAVE_NODE, "node missing")
class RequestProblemTest(unittest.TestCase):
    def check(self, url, failed, root=""):
        js = ("const R = require(process.argv[1]); "
              "console.log(JSON.stringify(R.requestProblem(process.argv[2], process.argv[3] === '1', process.argv[4] || null)))")
        r = subprocess.run(["node", "-e", js, str(SCRIPT), url, "1" if failed else "0", root], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_local_schemes_pass(self):
        for url in ("file:///tmp/a.png", "data:image/png;base64,AA==", "blob:null/1234", "about:blank"):
            self.assertIsNone(self.check(url, False), url)

    def test_outside_is_a_problem(self):
        self.assertEqual(self.check("https://cdn.example/gsap.js", False), "outside request https://cdn.example/gsap.js")
        self.assertEqual(self.check("http://127.0.0.1:8765/x", False), "outside request http://127.0.0.1:8765/x")

    def test_a_file_outside_the_scene_folder_is_a_problem(self):
        with tempfile.TemporaryDirectory() as d:
            root = os.path.realpath(d)
            scene = Path(root) / "scene"
            scene.mkdir()
            (Path(root) / "shared.png").write_bytes(b"x")
            (scene / "own.png").write_bytes(b"x")
            self.assertIsNone(self.check((scene / "own.png").as_uri(), False, str(scene)))
            self.assertEqual(self.check((Path(root) / "shared.png").as_uri(), False, str(scene)),
                             f"file outside the scene folder {Path(root) / 'shared.png'}")
            os.symlink(Path(root) / "shared.png", scene / "link.png")  # a link out of the folder is outside too
            self.assertIn("file outside the scene folder", self.check((scene / "link.png").as_uri(), False, str(scene)))
            (scene / "..image.png").write_bytes(b"x")  # two leading dots: inside the folder, but a dot name tree_hash skips
            got = self.check((scene / "..image.png").as_uri(), False, str(scene))
            self.assertIn("file the scene cache does not hash", got)
            self.assertNotIn("outside the scene folder", got)

    def test_a_file_the_scene_cache_skips_is_a_problem(self):
        # build.py's tree_hash skips dot names, locks and output folders: a change there would not render again
        with tempfile.TemporaryDirectory() as d:
            scene = Path(os.path.realpath(d))
            for rel in (".assets/a.png", ".a.png", "x.lock", "tts/a.wav", "sb_pieces/a.png", "scenes-out/a.png"):
                self.assertIn("file the scene cache does not hash", self.check((scene / rel).as_uri(), False, str(scene)), rel)
            self.assertIsNone(self.check((scene / "img" / "a_pieces.png").as_uri(), False, str(scene)))

    def test_the_out_stem_files_are_unhashed_too(self):  # tree_hash skips <stem> + OUT_FILES
        js = ("const R = require(process.argv[1]); console.log(JSON.stringify([R.unhashed('img/sb.sheet.jpg', 'sb'), "
              "R.unhashed('sb.sheet.jpg', 'sb'), R.unhashed('sb.sheet.jpg', null), R.unhashed('sb2.sheet.jpg', 'sb')]))")
        r = subprocess.run(["node", "-e", js, str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1]), [True, True, False, False])

    def test_the_skip_lists_match_build_py(self):
        import re
        build = (SCRIPTS / "build.py").read_text(encoding="utf-8")
        js = SCRIPT.read_text(encoding="utf-8")
        def names(src, pattern):
            m = re.search(pattern, src, re.S)
            self.assertIsNotNone(m, pattern)
            return re.findall(r"""['"]([^'"]+)['"]""", m.group(1))
        self.assertEqual(names(build, r"OUT_FILES = \((.*?)\)"), names(js, r"const OUT_FILES = \[(.*?)\]"))
        self.assertEqual(names(build, r"OUT_DIRS = \((.*?)\)"), names(js, r"const OUT_DIRS = new Set\(\[(.*?)\]"))
        self.assertEqual(names(build, r"OUT_DIR_ENDS = \((.*?)\)"), names(js, r"OUT_DIR_ENDS = \[(.*?)\]"))

    def test_a_failed_local_file_is_missing(self):
        self.assertEqual(self.check("file:///tmp/no%20such.png", True), "missing file /tmp/no such.png")
        self.assertIsNone(self.check("data:,x", True))


@unittest.skipUnless(have_playwright(), "node, ffmpeg or Playwright missing")
class RenderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def render(self, extra):
        html = self.dir / "scene.html"
        html.write_text(SCENE.format(extra=extra), encoding="utf-8")
        out = self.dir / "out.mp4"
        r = subprocess.run(["node", str(SCRIPT), str(html), str(out), "--secs", "0.2", "--fps", "10",
                            "--width", "320", "--height", "180"], capture_output=True, text=True, timeout=120)
        return r, out

    def test_a_clean_scene_renders(self):
        r, out = self.render("")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(out.is_file())

    def test_an_outside_request_fails_and_writes_nothing(self):
        r, out = self.render('<img src="https://cdn.invalid/x.png">')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("outside request https://cdn.invalid/x.png", r.stderr)
        self.assertFalse(out.exists())

    def test_a_file_from_the_parent_folder_fails(self):
        (self.dir.parent / f"{self.dir.name}-shared.png").write_bytes(b"x")
        try:
            r, out = self.render(f'<img src="../{self.dir.name}-shared.png">')
        finally:
            (self.dir.parent / f"{self.dir.name}-shared.png").unlink()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("file outside the scene folder", r.stderr)
        self.assertFalse(out.exists())

    def test_a_seek_that_throws_after_the_first_frame_leaves_no_mp4(self):
        html = self.dir / "scene.html"
        html.write_text("""<!doctype html><body><script>window.__seek = t => { if (t > 0) throw new Error('boom'); };
window.__ready = true;</script></body>""", encoding="utf-8")
        out = self.dir / "out.mp4"
        r = subprocess.run(["node", str(SCRIPT), str(html), str(out), "--secs", "0.5", "--fps", "10",
                            "--width", "320", "--height", "180"], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("boom", r.stderr)
        self.assertFalse(out.exists())

    def test_a_failure_keeps_an_earlier_good_output(self):
        r, out = self.render("")
        self.assertEqual(r.returncode, 0, r.stderr)
        good = out.read_bytes()
        html = self.dir / "scene.html"
        html.write_text("<!doctype html><body><script>window.__ready = true;</script></body>", encoding="utf-8")  # no __seek
        r = subprocess.run(["node", str(SCRIPT), str(html), str(out), "--secs", "0.2", "--fps", "10",
                            "--width", "320", "--height", "180"], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(out.read_bytes(), good)
        self.assertFalse(list(self.dir.glob(".*.tmp.mp4")))

    def test_a_missing_local_file_fails_and_writes_nothing(self):
        r, out = self.render('<img src="img/missing.png">')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("missing file", r.stderr)
        self.assertIn("img/missing.png", r.stderr)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
