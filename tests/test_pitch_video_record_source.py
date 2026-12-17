#!/usr/bin/env python3
"""pitch-video record_source.cjs without Playwright: the in-process static server (types, 404, path escape,
directory index, a cold burst of requests, backlog 128), the --port / --serve / --reuse-server rules and the
failed-request watcher. The module exports these when it is required instead of run; every case skips when node
is missing. No network beyond 127.0.0.1.

Run:  python3 tests/test_pitch_video_record_source.py
"""
from __future__ import annotations

import functools
import http.server
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "plugins" / "narrated-video" / "skills" / "pitch-video" / "scripts" / "record_source.cjs"
HAVE_NODE = bool(shutil.which("node"))


def run_node(js: str, *args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    """Runs `js` with the module path in env REC; the script prints its result as JSON on the last line."""
    env = dict(os.environ, REC=str(SCRIPT))
    return subprocess.run(["node", "-e", js, "--", *args], capture_output=True, text=True, env=env, timeout=timeout)


def last_json(proc: subprocess.CompletedProcess):
    if proc.returncode != 0:
        raise AssertionError(f"node exit {proc.returncode}\nstdout: {proc.stdout}\nstderr: {proc.stderr}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["node", str(SCRIPT), *args], capture_output=True, text=True, timeout=60)


class BusyPort:
    """A foreign HTTP server on a free 127.0.0.1 port, as a stray server of another checkout would be.
    root_status: answer `/` with that status (an app whose root fails still holds the port)."""

    def __init__(self, root_status: int | None = None):
        self.root_status = root_status

    def __enter__(self):
        self.dir = tempfile.mkdtemp(prefix="rec-busy-")
        attrs = {"log_message": lambda *a: None}
        if self.root_status:
            status = self.root_status

            def do_GET(handler):
                if handler.path != "/":
                    return http.server.SimpleHTTPRequestHandler.do_GET(handler)
                handler.send_response(status)
                handler.send_header("Content-Length", "0")
                handler.end_headers()

            attrs["do_GET"] = do_GET
        quiet = type("Quiet", (http.server.SimpleHTTPRequestHandler,), attrs)
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(quiet, directory=self.dir))
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        shutil.rmtree(self.dir, ignore_errors=True)


SERVER_JS = r"""
const net = require('net'), http = require('http');
const seen = [];
const listen0 = net.Server.prototype.listen;
net.Server.prototype.listen = function (...a) { seen.push(a.filter(x => typeof x !== 'function')); return listen0.apply(this, a); };
const R = require(process.env.REC);
const raw = (port, method, p) => new Promise((ok, no) => {
  const q = http.request({ host: '127.0.0.1', port, method, path: p }, r => { r.resume(); r.on('end', () => ok({ s: r.statusCode, h: r.headers })); });
  q.on('error', no); q.end();
});
(async () => {
  const server = await R.startServer(process.argv[1], 0), port = server.address().port, out = { port, listen: seen };
  for (const p of ['/', '/app.mjs', '/mod.js', '/lib.wasm', '/pic.png', '/data.bin', '/missing.png', '/sub/', '/sub?x=1'])
    out[p] = await raw(port, 'GET', p).then(r => ({ s: r.s, type: r.h['content-type'] || null, loc: r.h.location || null }));
  out.escape = [await raw(port, 'GET', '/../secret.txt'), await raw(port, 'GET', '/%2e%2e/secret.txt'),
    await raw(port, 'GET', '/sub/%2e%2e%2f%2e%2e%2fsecret.txt')].map(r => r.s);
  out.nul = (await raw(port, 'GET', '/app.mjs%00.png')).s;
  out.post = await raw(port, 'POST', '/app.mjs').then(r => ({ s: r.s, allow: r.h.allow }));
  out.head = await raw(port, 'HEAD', '/app.mjs').then(r => ({ s: r.s, len: r.h['content-length'] }));
  // As many simultaneous connects as the backlog holds: each fits in the listen queue even before one is accepted.
  // (More than that is reset by the kernel on macOS, whose somaxconn is 128 too: 150 gave exactly 22 ECONNRESET.)
  const burst = await Promise.all(Array.from({ length: R.BACKLOG }, (_, i) =>
    fetch(`http://127.0.0.1:${port}/${i % 2 ? 'app.mjs' : 'pic.png'}?n=${i}`).then(async r => { await r.arrayBuffer(); return r.status; }).catch(e => String(e))));
  out.burst = burst.filter(s => s !== 200);
  out.answers = await R.answers(port);
  await new Promise(r => { server.close(r); server.closeAllConnections(); });
  out.answersAfter = await R.answers(port);
  console.log(JSON.stringify(out));
})();
"""


@unittest.skipUnless(HAVE_NODE, "node missing")
class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="rec-src-"))
        site = cls.tmp / "site"
        (site / "sub").mkdir(parents=True)
        (site / "index.html").write_text("<script type=module src=app.mjs></script>")
        (site / "app.mjs").write_text("export const x = 1;\n" * 50)
        (site / "mod.js").write_text("1;")
        (site / "lib.wasm").write_bytes(b"\0asm\1\0\0\0")
        (site / "pic.png").write_bytes(b"\x89PNG" + b"\0" * 4000)
        (site / "data.bin").write_bytes(b"\1\2")
        (site / "sub" / "index.html").write_text("sub")
        (cls.tmp / "secret.txt").write_text("outside")
        cls.r = last_json(run_node(SERVER_JS, str(site)))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_listens_on_loopback_with_backlog_128(self):
        # The backlog is not observable from outside the process, so the listen call itself is recorded.
        self.assertIn([0, "127.0.0.1", 128], self.r["listen"])
        self.assertGreater(self.r["port"], 0)

    def test_types_the_browser_checks(self):
        self.assertEqual(self.r["/app.mjs"]["type"], "text/javascript; charset=utf-8")
        self.assertEqual(self.r["/mod.js"]["type"], "text/javascript; charset=utf-8")
        self.assertEqual(self.r["/lib.wasm"]["type"], "application/wasm")
        self.assertEqual(self.r["/pic.png"]["type"], "image/png")
        self.assertEqual(self.r["/data.bin"]["type"], "application/octet-stream")
        self.assertTrue(self.r["/"]["type"].startswith("text/html"))

    def test_missing_file_is_404(self):
        self.assertEqual(self.r["/missing.png"]["s"], 404)

    def test_directory_serves_index_and_redirects_without_slash(self):
        self.assertEqual(self.r["/sub/"]["s"], 200)
        self.assertEqual(self.r["/sub?x=1"]["s"], 301)
        self.assertEqual(self.r["/sub?x=1"]["loc"], "/sub/?x=1")

    def test_nothing_outside_the_directory(self):
        for status in self.r["escape"]:
            self.assertIn(status, (403, 404))
            self.assertNotEqual(status, 200)
        self.assertEqual(self.r["nul"], 400)

    def test_get_and_head_only(self):
        self.assertEqual(self.r["post"]["s"], 405)
        self.assertEqual(self.r["post"]["allow"], "GET, HEAD")
        self.assertEqual(self.r["head"]["s"], 200)
        self.assertEqual(self.r["head"]["len"], str(len("export const x = 1;\n" * 50)))

    def test_cold_burst_loses_nothing(self):
        # A burst of BACKLOG (128) connects; python3 -m http.server's backlog of 5 is what lost files of a cold load.
        self.assertEqual(self.r["burst"], [])

    def test_close_frees_the_port(self):
        self.assertTrue(self.r["answers"])
        self.assertFalse(self.r["answersAfter"])


PORT_JS = r"""
const R = require(process.env.REC);
console.log(JSON.stringify([R.parsePort(undefined), R.parsePort('auto'), R.parsePort('8000')]));
"""

SERVE_JS = r"""
const R = require(process.env.REC);
(async () => {
  const [dir, port, reuse] = process.argv.slice(1);
  const site = await R.serve(dir, port === 'auto' ? 'auto' : Number(port), reuse === '1');
  const out = { own: !!site.server, port: site.port, answers: await R.answers(site.port) };
  await R.closeServer();
  console.log(JSON.stringify(out));
})();
"""


@unittest.skipUnless(HAVE_NODE, "node missing")
class PortTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rec-port-"))
        (self.tmp / "index.html").write_text("ok")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_parse_port(self):
        self.assertEqual(last_json(run_node(PORT_JS)), [8894, "auto", 8000])
        for bad in ("0", "abc", "70000", "80.5"):
            p = run_node("require(process.env.REC).parsePort(process.argv[1])", bad)
            self.assertEqual(p.returncode, 2, bad)
            self.assertIn("--port must be", p.stderr)

    def test_auto_picks_a_free_port_and_prints_it(self):
        p = run_node(SERVE_JS, str(self.tmp), "auto", "0")
        r = last_json(p)
        self.assertTrue(r["own"])
        self.assertGreater(r["port"], 0)
        self.assertTrue(r["answers"])
        self.assertIn(f"on http://127.0.0.1:{r['port']}/ (--port auto)", p.stdout)

    def test_busy_port_is_refused(self):
        with BusyPort() as busy:
            p = run_node(SERVE_JS, str(self.tmp), str(busy.port), "0")
        self.assertEqual(p.returncode, 2)
        self.assertIn(f"port {busy.port} already answers", p.stderr)
        self.assertIn("--reuse-server", p.stderr)

    def test_busy_port_is_used_with_reuse_server(self):
        with BusyPort() as busy:
            p = run_node(SERVE_JS, str(self.tmp), str(busy.port), "1")
            r = last_json(p)
        self.assertEqual(r, {"own": False, "port": busy.port, "answers": True})
        self.assertIn("already answers: using it", p.stdout)

    def test_root_503_still_counts_as_busy(self):
        with BusyPort(root_status=503) as busy:
            refused = run_node(SERVE_JS, str(self.tmp), str(busy.port), "0")
            r = last_json(run_node(SERVE_JS, str(self.tmp), str(busy.port), "1"))
        self.assertEqual(refused.returncode, 2)
        self.assertIn(f"port {busy.port} already answers", refused.stderr)
        self.assertEqual(r, {"own": False, "port": busy.port, "answers": True})

    def test_free_fixed_port_gets_own_server(self):
        with BusyPort() as probe:
            port = probe.port   # free again once the probe server is closed
        r = last_json(run_node(SERVE_JS, str(self.tmp), str(port), "0"))
        self.assertEqual(r, {"own": True, "port": port, "answers": True})

    def test_cli_refuses_busy_port_before_playwright(self):
        out = self.tmp / "rec" / "a.mp4"
        with BusyPort() as busy:
            p = run_cli("--url", "/index.html", "--serve", str(self.tmp), "--port", str(busy.port), "--out", str(out))
        self.assertEqual(p.returncode, 2)
        self.assertIn("already answers", p.stderr)
        self.assertFalse(out.parent.exists())

    def test_cli_option_combinations(self):
        out = str(self.tmp / "a.mp4")
        cases = [
            (["--url", "/index.html", "--port", "auto"], "--port auto needs --serve"),
            (["--url", "http://127.0.0.1:9/x", "--serve", str(self.tmp), "--port", "auto"], "--port auto needs --serve"),
            (["--url", "/index.html", "--reuse-server"], "--reuse-server needs --serve"),
            (["--url", "/index.html", "--serve", str(self.tmp), "--port", "auto", "--reuse-server"], "--reuse-server needs --serve"),
        ]
        for args, msg in cases:
            p = run_cli(*args, "--out", out)
            self.assertEqual(p.returncode, 2, args)
            self.assertIn(msg, p.stderr, args)


WATCH_JS = r"""
const { EventEmitter } = require('events');
const R = require(process.env.REC);
const pg = new EventEmitter();
pg.url = () => 'http://127.0.0.1:8894/index.html?demo=1';
const req = (method, url, why) => ({ method: () => method, url: () => url, failure: () => (why ? { errorText: why } : null) });
const resp = (url, status) => ({ url: () => url, status: () => status, request: () => req('GET', url) });
const w = R.watchRequests(pg, 'http://127.0.0.1:8894/index.html?demo=1', 4);
pg.emit('requestfailed', req('GET', 'http://127.0.0.1:8894/app.mjs', 'net::ERR_EMPTY_RESPONSE'));
pg.emit('requestfailed', req('GET', 'http://127.0.0.1:8894/app.mjs', 'net::ERR_EMPTY_RESPONSE'));
pg.emit('response', resp('http://127.0.0.1:8894/img/a.png', 404));
pg.emit('response', resp('http://127.0.0.1:8894/img/a.png', 404));
pg.emit('response', resp('http://127.0.0.1:8894/ok.png', 200));
pg.emit('response', resp('http://127.0.0.1:8894/r', 304));
pg.emit('response', resp('https://cdn.example.org/x.js', 404));
pg.emit('requestfailed', req('POST', 'https://cdn.example.org/log', null));
const before = w.lines();
pg.emit('response', resp('http://127.0.0.1:8894/b.png', 500));
pg.emit('response', resp('http://127.0.0.1:8894/c.png', 403));
const capped = w.lines(), count = w.count();
w.stop();
pg.emit('requestfailed', req('GET', 'http://127.0.0.1:8894/late.js', 'net::ERR_ABORTED'));
const long = 'http://127.0.0.1:8894/' + 'a'.repeat(200);
const lp = new EventEmitter(), lw = R.watchRequests(lp, 'http://127.0.0.1:8894/');
lp.emit('requestfailed', req('GET', long + '1.js', 'net::ERR_FAILED'));
lp.emit('requestfailed', req('GET', long + '2.js', 'net::ERR_FAILED'));
const rp = new EventEmitter(), rw = R.watchRequests(rp, 'http://127.0.0.1:8894/');
rp.url = () => 'http://localhost:8894/app/';
rp.emit('response', resp('http://localhost:8894/missing.js', 404));
rp.emit('response', resp('http://127.0.0.1:8894/gone.png', 404));
rp.emit('response', resp('https://cdn.example.org/y.js', 404));
const np = new EventEmitter(), main = {}, other = {}, nw = R.watchRequests(np, 'http://127.0.0.1:8894/start');
np.url = () => 'http://127.0.0.1:8894/start';
np.mainFrame = () => main;
const navResp = (url, status, frame) => ({ url: () => url, status: () => status, frame: () => frame,
  request: () => Object.assign(req('GET', url), { isNavigationRequest: () => true }) });
np.emit('response', navResp('http://localhost:8894/error', 503, main));
np.emit('response', navResp('https://other.example.org/frame', 404, other));
np.emit('response', resp('https://cdn.example.org/z.js', 404));
const fp = new EventEmitter(), f = R.watchRequests(fp, 'file:///tmp/x/index.html');
fp.emit('response', resp('file:///tmp/x/a.png', 404));
fp.emit('requestfailed', req('GET', 'file:///tmp/x/b.png', 'net::ERR_FILE_NOT_FOUND'));
console.log(JSON.stringify({ before, capped, count, after: w.lines(), file: f.lines(), longCount: lw.count(),
  redirected: rw.lines(), navigation: nw.lines(),
  listeners: pg.listenerCount('response') + pg.listenerCount('requestfailed') }));
"""


@unittest.skipUnless(HAVE_NODE, "node missing")
class WatchRequestsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = last_json(run_node(WATCH_JS))

    def test_failed_and_same_origin_errors_once_each(self):
        self.assertEqual(self.r["before"], [
            "request: GET http://127.0.0.1:8894/app.mjs → net::ERR_EMPTY_RESPONSE",
            "request: GET http://127.0.0.1:8894/img/a.png → HTTP 404",
            "request: POST https://cdn.example.org/log → failed",
        ])

    def test_cap_ends_with_a_more_line(self):
        self.assertEqual(self.r["count"], 5)
        self.assertEqual(len(self.r["capped"]), 4)
        self.assertEqual(self.r["capped"][-1], "request: +2 more failed requests")

    def test_long_urls_with_one_prefix_stay_apart(self):
        self.assertEqual(self.r["longCount"], 2)

    def test_redirect_to_another_origin_keeps_status_errors(self):
        self.assertEqual(self.r["redirected"], [
            "request: GET http://localhost:8894/missing.js → HTTP 404",
            "request: GET http://127.0.0.1:8894/gone.png → HTTP 404",
        ])

    def test_main_page_error_from_another_origin_counts(self):
        # the redirect target's response comes before pg.url() changes; an iframe's navigation does not count
        self.assertEqual(self.r["navigation"], ["request: GET http://localhost:8894/error → HTTP 503"])

    def test_file_page_has_no_status_rule(self):
        self.assertEqual(self.r["file"], ["request: GET file:///tmp/x/b.png → net::ERR_FILE_NOT_FOUND"])

    def test_nothing_after_stop(self):
        self.assertEqual(self.r["after"], self.r["capped"])
        self.assertEqual(self.r["listeners"], 0)


LOW_FPS_JS = """
const R = require(process.env.REC);
console.log(JSON.stringify({
  threshold: R.LOW_FPS_WARN,
  staticPage: R.lowFpsWarning(10, 18, false),
  pulse: R.lowFpsWarning(10, 18, true),
  steady: R.lowFpsWarning(540, 18, false),
  atThreshold: R.lowFpsWarning(90, 18, false),
  justBelow: R.lowFpsWarning(89, 18, false),
  stretched: R.lowFpsWarning(8, 1, false),
  stretchedLonger: R.lowFpsWarning(8, 3.2, false),
}));
"""


@unittest.skipUnless(HAVE_NODE, "node missing")
class LowFpsWarningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = last_json(run_node(LOW_FPS_JS))

    def test_static_page_without_pulse_warns_with_one_decimal(self):
        self.assertEqual(self.r["staticPage"], "warning: 10 frames in 18.0 s (0.6 fps): "
                         "a static page records few frames; pass --pulse for a steady frame rate")

    def test_pulse_prints_nothing(self):
        self.assertIsNone(self.r["pulse"])

    def test_threshold_is_5_fps(self):
        self.assertEqual(self.r["threshold"], 5)
        self.assertIsNone(self.r["atThreshold"])
        self.assertIn("(4.9 fps)", self.r["justBelow"])

    def test_measured_seconds_decide_not_the_requested_ones(self):
        # --secs 1 with a click on a missing element records ~3.2 s: 8 frames are 2.5 fps, not 8 fps
        self.assertIsNone(self.r["stretched"])
        self.assertIn("8 frames in 3.2 s (2.5 fps)", self.r["stretchedLonger"])

    def test_steady_rate_prints_nothing(self):
        self.assertIsNone(self.r["steady"])


LEVEL_JS = """
const R = require(process.env.REC), fs = require('fs'), path = require('path'), os = require('os');
const { execFileSync } = require('child_process');
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rec-level-'));
const mk = (name, src) => { const f = path.join(dir, name); execFileSync('ffmpeg', ['-y', '-v', 'error', '-f', 'lavfi', '-i', src, '-t', '1', '-c:a', 'aac', f]); return f; };
const loud = R.level(mk('loud.mp4', 'sine=f=440:sample_rate=48000')), quiet = R.level(mk('quiet.mp4', 'anullsrc=r=48000:cl=stereo'));
const bad = v => { try { require('child_process').execFileSync('node', [process.env.REC, '--url', '/x', '--out', 'x.mp4', '--min-level', v], { stdio: 'pipe' }); return 0; } catch (e) { return e.status; } };
console.log(JSON.stringify({
  def: R.MIN_LEVEL, parsedDefault: R.parseMinLevel(undefined), off: R.parseMinLevel('off'), n: R.parseMinLevel('-45'),
  badPositive: bad('3'), badWord: bad('loud'),
  loudMean: loud && loud.mean, quietMean: quiet && quiet.mean,
  refuseQuiet: R.silentTake(quiet, -60), refuseInf: R.silentTake({ mean: -Infinity, max: -Infinity }, -60), passLoud: R.silentTake(loud, -60), offPasses: R.silentTake(quiet, null),
  unknownPasses: R.silentTake(null, -60), edge: R.silentTake({ mean: -60, max: -50 }, -60), under: !!R.silentTake({ mean: -60.1, max: -50 }, -60),
}));
fs.rmSync(dir, { recursive: true, force: true });
"""


@unittest.skipUnless(HAVE_NODE and shutil.which("ffmpeg"), "node or ffmpeg missing")
class SilentTakeTests(unittest.TestCase):
    """A take whose captured sound is under --min-level (default -60 dB) is refused with exit 1."""

    @classmethod
    def setUpClass(cls):
        cls.r = last_json(run_node(LEVEL_JS))

    def test_default_and_parsing(self):
        self.assertEqual(self.r["def"], -60)
        self.assertEqual(self.r["parsedDefault"], -60)
        self.assertIsNone(self.r["off"])
        self.assertEqual(self.r["n"], -45)

    def test_bad_values_are_usage_errors(self):
        self.assertEqual(self.r["badPositive"], 2)
        self.assertEqual(self.r["badWord"], 2)

    def test_digital_silence_is_refused(self):
        self.assertLess(self.r["quietMean"], -80)   # AAC silence decodes to about -91 dB, as the silent takes did
        self.assertIn("REFUSED: the take is silent", self.r["refuseQuiet"])
        self.assertIn("--min-level -60 dB", self.r["refuseQuiet"])
        self.assertIn("mean -inf dB", self.r["refuseInf"])

    def test_a_tone_passes(self):
        self.assertGreater(self.r["loudMean"], -30)
        self.assertIsNone(self.r["passLoud"])

    def test_off_and_unknown_level_pass(self):
        self.assertIsNone(self.r["offPasses"])
        self.assertIsNone(self.r["unknownPasses"])

    def test_threshold_is_strict(self):
        self.assertIsNone(self.r["edge"])
        self.assertTrue(self.r["under"])


if __name__ == "__main__":
    unittest.main()
