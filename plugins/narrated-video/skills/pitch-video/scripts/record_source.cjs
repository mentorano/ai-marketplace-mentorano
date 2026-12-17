// Records one stretch of a local web app or game, picture AND its own sound, for the pitch storyboard.
//
//   node record_source.cjs --url <URL|/path> --out rec/<name>.mp4 [--secs 40] [--warm 3]
//        [--vw 960 --vh 540 --dpr 2] [--touch] [--probe "<js expression>"] [--probe-every 0.5]
//        [--actions '<json>'|@file] [--storage '<json>'|@file] [--clap] [--pulse]
//        [--serve <dir> [--reuse-server]] [--port 8894|auto] [--mode cdp|playwright] [--chrome <path>] [--allow-remote]
//        [--min-level -60|off]
//
// → rec/<name>.mp4 (H.264 crf 16, 30 fps constant, + AAC 192k only when sound was captured; meta "audio") and rec/<name>.json (the meta and the probe log
// that build.py's "find" reads). A "/path" URL goes to 127.0.0.1:<port>: the recorder's own static server with --serve
// (a port that already answers is refused unless --reuse-server; --port auto takes a free one), or whatever answers there.
// Mode cdp (default): CDP screencast, every JPEG with its own timestamp (sharper than recordVideo's 1 Mbit VP8),
// and the audio tee: every AudioContext and every <audio>/<video> is copied into one MediaRecorder.
// Mode playwright: recordVideo, no sound; probe times are wall clock from the page's creation.
// A take whose captured sound has a mean level under --min-level (default -60 dB) is refused with exit 1: the sound went
// somewhere the tee did not hear (one product played into a second, unrecorded AudioContext and its takes came out at -91 dB).
const path = require('path');
const fs = require('fs');
const os = require('os');
const http = require('http');
const { execFileSync, spawnSync } = require('child_process');

const FPS = 30;
const MIN_LEVEL = -60;    // dB: a captured sound with a lower mean level is a silent take (exit 1); --min-level off skips it
const LOW_FPS_WARN = 5;   // (a recording below this many screencast frames per second without --pulse gets a warning)
const fail = (msg, code = 2) => { console.error(`record_source: ${msg}`); process.exit(code); };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const USAGE = `usage: node record_source.cjs --url <URL|/path> --out rec/<name>.mp4 [--secs 40] [--warm 3]
     [--vw 960 --vh 540 --dpr 2] [--touch] [--probe "<js expression>"] [--probe-every 0.5]
     [--actions '<json>'|@file] [--storage '<json>'|@file] [--clap] [--pulse]
     [--serve <dir> [--reuse-server]] [--port 8894|auto] [--mode cdp|playwright] [--chrome <path>] [--allow-remote]
     [--min-level -60|off]
  --actions '[{"t":2,"click":"#start"},{"t":4,"key":"ArrowLeft","hold":0.6},{"t":6,"tap":[x,y]},{"t":8,"js":"…"}]'
  Nothing is clicked unless an action says so; sound plays without a gesture (autoplay policy flag).`;
const badArg = msg => { console.error(`record_source: ${msg}\n${USAGE}`); process.exit(2); };

// What this process owns and must stop on every way out: fail(), an exception, SIGINT/SIGTERM (also while it waits
// for a record slot). Playwright kills the browsers it launched on exit; the server and the slot are ours.
const owned = { srv: null, release: null };
function closeServer() {
  const s = owned.srv;
  owned.srv = null;
  if (!s) return Promise.resolve();
  return new Promise(r => { s.close(() => r()); s.closeAllConnections?.(); });
}
function cleanup() {
  closeServer();
  if (owned.release) { owned.release(); owned.release = null; }
}

// Playwright comes from a dir of the user's choice, never from the target app's tree.
function playwright() {
  const paths = [process.env.PLAYWRIGHT_DIR, process.cwd(), __dirname].filter(Boolean);
  try {
    return require(require.resolve('playwright', { paths }));
  } catch {
    return fail(`playwright not found in ${paths.join(', ')}; run npm install in ${__dirname} or set PLAYWRIGHT_DIR`);
  }
}

function parseArgs(argv) {
  const flags = new Set(['--touch', '--clap', '--pulse', '--allow-remote', '--reuse-server']);
  const o = {};
  if (argv.includes('--help') || argv.includes('-h')) { console.log(USAGE); process.exit(0); }
  for (let i = 0; i < argv.length; i++) {
    const k = argv[i];
    if (!k.startsWith('--')) badArg(`unexpected argument "${k}"`);
    if (flags.has(k)) { o[k.slice(2)] = true; continue; }
    if (i + 1 >= argv.length) badArg(`${k} needs a value`);
    o[k.slice(2)] = argv[++i];
  }
  const known = ['url', 'out', 'secs', 'warm', 'vw', 'vh', 'dpr', 'touch', 'probe', 'probe-every', 'actions', 'storage',
    'clap', 'pulse', 'serve', 'reuse-server', 'port', 'mode', 'chrome', 'allow-remote', 'min-level'];
  for (const k of Object.keys(o)) if (!known.includes(k)) badArg(`unknown option --${k}`);
  return o;
}

// '<json>' or '@file' (a long action list reads better from a file).
function jsonArg(v, name) {
  if (v == null) return null;
  const text = v.startsWith('@') ? fs.readFileSync(path.resolve(v.slice(1)), 'utf8') : v;
  try { return JSON.parse(text); } catch (e) { return fail(`--${name}: not JSON (${e.message})`); }
}

const num = (v, d, name) => {
  if (v == null) return d;
  const x = Number(v);
  if (!Number.isFinite(x) || x < 0) fail(`--${name} must be a number ≥ 0, got "${v}"`);
  return x;
};

// A recording drives a real app; by default it only talks to this machine, so it never acts on a live system by accident.
function checkLocal(url, allowRemote) {
  if (allowRemote) return;
  let u = null;
  try { u = new URL(url); } catch { /* reported below */ }
  if (u && u.protocol === 'file:') return;
  if (u && u.protocol === 'http:' && (u.hostname === 'localhost' || u.hostname === '127.0.0.1')) return;
  fail(`--url must be http://localhost:<port>, http://127.0.0.1:<port> or file://, got "${url}"; pass --allow-remote to record another host`);
}

// Types the browser checks: a module script needs a JavaScript type and instantiateStreaming needs application/wasm.
const TYPES = {
  '.html': 'text/html; charset=utf-8', '.htm': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8', '.cjs': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.json': 'application/json', '.map': 'application/json', '.txt': 'text/plain; charset=utf-8', '.xml': 'application/xml',
  '.wasm': 'application/wasm', '.svg': 'image/svg+xml', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
  '.gif': 'image/gif', '.webp': 'image/webp', '.avif': 'image/avif', '.ico': 'image/x-icon', '.mp3': 'audio/mpeg',
  '.ogg': 'audio/ogg', '.oga': 'audio/ogg', '.wav': 'audio/wav', '.m4a': 'audio/mp4', '.aac': 'audio/aac', '.flac': 'audio/flac',
  '.mp4': 'video/mp4', '.webm': 'video/webm', '.ogv': 'video/ogg', '.woff': 'font/woff', '.woff2': 'font/woff2',
  '.ttf': 'font/ttf', '.otf': 'font/otf', '.glb': 'model/gltf-binary', '.gltf': 'model/gltf+json',
};
const BACKLOG = 128;   // (python3 -m http.server listens with 5 and lost modules and images of a cold page load)

// A static file server for <dir> on 127.0.0.1: GET/HEAD only, a directory serves its index.html, nothing outside <dir>.
function staticHandler(dir) {
  const root = path.resolve(dir), inside = root.endsWith(path.sep) ? root : root + path.sep;
  return (req, res) => {
    const end = (code, text) => { res.writeHead(code, { 'Content-Type': 'text/plain; charset=utf-8' }); res.end(text); };
    if (req.method !== 'GET' && req.method !== 'HEAD') { res.setHeader('Allow', 'GET, HEAD'); return end(405, 'method not allowed'); }
    let u, file;
    try { u = new URL(req.url, 'http://127.0.0.1'); file = path.join(root, decodeURIComponent(u.pathname)); } catch { return end(400, 'bad path'); }
    if (file.includes('\0')) return end(400, 'bad path');   // (fs throws on a NUL byte instead of calling back)
    if (file !== root && !file.startsWith(inside)) return end(403, 'outside the served directory');
    fs.stat(file, (err, st) => {
      if (!err && st.isDirectory()) {
        // (/dir → /dir/, so the index's relative URLs resolve inside dir)
        if (!u.pathname.endsWith('/')) { res.writeHead(301, { Location: u.pathname + '/' + u.search }); return res.end(); }
        file = path.join(file, 'index.html');
        try { st = fs.statSync(file); } catch (e) { err = e; }
      }
      if (err || !st.isFile()) return end(404, 'not found');
      res.writeHead(200, { 'Content-Type': TYPES[path.extname(file).toLowerCase()] || 'application/octet-stream',
        'Content-Length': st.size, 'Cache-Control': 'no-store' });
      if (req.method === 'HEAD') return res.end();
      fs.createReadStream(file).on('error', () => res.destroy()).pipe(res);
    });
  };
}

// Resolves with the listening server; port 0 takes a free one (read it from server.address().port).
function startServer(dir, port) {
  const server = http.createServer(staticHandler(dir));
  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, '127.0.0.1', BACKLOG, () => { server.off('error', reject); resolve(server); });
  });
}

// Any HTTP response counts: a running app whose root fails with 5xx still holds the port.
const answers = port => fetch(`http://127.0.0.1:${port}/`).then(() => true).catch(() => false);

// --port: a number, or 'auto' (a free port chosen when the server starts).
function parsePort(v) {
  if (v == null) return 8894;
  if (v === 'auto') return 'auto';
  const x = Number(v);
  if (!Number.isInteger(x) || x < 1 || x > 65535) fail(`--port must be 1–65535 or auto, got "${v}"`);
  return x;
}

// The site → { server, port }. With --serve: our own server; a port that already answers is refused, since it can
// be a stray server of another checkout, unless --reuse-server says to use it. Without --serve: whatever answers.
async function serve(dir, port, reuse) {
  if (!dir) return { server: null, port };
  if (!fs.existsSync(dir) || !fs.statSync(dir).isDirectory()) fail(`--serve ${dir}: no such directory`);
  if (port !== 'auto' && await answers(port)) {
    if (!reuse) fail(`port ${port} already answers; another server runs there. Stop your own, pick another --port or --port auto, or pass --reuse-server to record that server`);
    console.log(`(port ${port} already answers: using it, --reuse-server)`);
    return { server: null, port };
  }
  let server;
  try {
    server = owned.srv = await startServer(dir, port === 'auto' ? 0 : port);
  } catch (e) {
    return fail(`cannot serve ${dir} on 127.0.0.1:${port === 'auto' ? 0 : port}: ${e.code || e.message}`);
  }
  const bound = server.address().port;
  console.log(`serving ${path.resolve(dir)} on http://127.0.0.1:${bound}/${port === 'auto' ? ' (--port auto)' : ''}`);
  return { server, port: bound };
}

// Failed requests: every requestfailed event and each same-origin response ≥ 400 (a 404 is a missing module or image,
// not a network failure), as "request: <METHOD> <url> → <reason|HTTP n>", each once. lines() gives at most `cap` lines,
// the last one "+N more failed requests" when there were more. stop() before the context closes: closing aborts the
// requests that are still open, and those are not the take's.
function watchRequests(pg, pageUrl, cap = 10) {
  let origin = null;
  try { origin = new URL(pageUrl).origin; } catch { /* no status rule */ }
  if (origin === 'null') origin = null;   // (file:// has no origin and no HTTP status)
  const seen = new Map();   // full method+URL+reason → the shown line (URL cut to 200)
  let on = true;
  const add = (req, why) => {
    const key = `${req.method()} ${req.url()} ${why}`;
    if (on && !seen.has(key)) seen.set(key, `request: ${req.method()} ${req.url().slice(0, 200)} → ${why}`);
  };
  const originOf = u => { try { const o = new URL(u).origin; return o === 'null' ? null : o; } catch { return null; } };
  const failed = req => add(req, (req.failure() && req.failure().errorText) || 'failed');
  // (same origin: the first URL's, or the page's current one after a redirect to another host; the main page's own
  // document counts from any origin, since pg.url() changes only after its response)
  const mainDoc = r => !!r.request().isNavigationRequest?.() && r.frame?.() === pg.mainFrame?.();
  const response = r => {
    const o = originOf(r.url());
    if (r.status() >= 400 && (mainDoc(r) || (o && (o === origin || o === originOf(pg.url?.()))))) add(r.request(), `HTTP ${r.status()}`);
  };
  pg.on('requestfailed', failed);
  pg.on('response', response);
  return {
    stop() { if (on) { on = false; pg.off('requestfailed', failed); pg.off('response', response); } },
    count: () => seen.size,
    lines() {
      const all = [...seen.values()];
      return all.length <= cap ? all : [...all.slice(0, cap - 1), `request: +${all.length - cap + 1} more failed requests`];
    },
  };
}

// At most two recordings at once: a third Chrome broke the timing of the others. A slot is a file made with O_EXCL;
// a slot whose process died is taken over.
async function recordSlot() {
  const dir = process.env.TMPDIR || os.tmpdir();
  const alive = pid => { try { process.kill(pid, 0); return true; } catch { return false; } };
  let said = false;
  for (;;) {
    for (let i = 0; i < 2; i++) {
      const f = path.join(dir, `pitch-video-record.${i}.lock`);
      try {
        fs.writeFileSync(f, String(process.pid), { flag: 'wx' });
        return () => { try { if (fs.readFileSync(f, 'utf8') === String(process.pid)) fs.unlinkSync(f); } catch { /* gone */ } };
      } catch {
        let pid = 0;
        try { pid = Number(fs.readFileSync(f, 'utf8')); } catch { continue; }
        if (!pid || !alive(pid)) { try { fs.unlinkSync(f); } catch { /* raced */ } }
      }
    }
    if (!said) { said = true; console.log('waiting for a record slot'); }
    await sleep(300 + Math.random() * 300);
  }
}

// The audio tee. Every real AudioContext gets a gain in place of its destination: the gain feeds the speakers AND a
// MediaStreamDestination of its own. The first context records: its tee goes straight into one mixer gain →
// MediaStreamDestination → MediaRecorder (opus 160 kbit/s, 1 s chunks); every other context's stream enters it through
// createMediaStreamSource, also for contexts created later (a page with a music context and an effects context is
// recorded whole). <audio>/<video> are routed through createMediaElementSource on their first play().
const TEE_JS = `(() => { if (window.__rec) return;
  const R = window.__rec = { chunks: [], ctxs: 0, joined: 0, startEpoch: null, err: null, ctx: null, mix: null, mr: null };
  const note = e => { R.err = (R.err ? R.err + '; ' : '') + String(e); };
  const P = (window.BaseAudioContext || window.AudioContext).prototype;
  const D = Object.getOwnPropertyDescriptor(P, 'destination'), tees = new WeakMap();
  Object.defineProperty(P, 'destination', { configurable: true, get() {
    const real = D.get.call(this);
    if (!(this instanceof AudioContext)) return real;   // (an OfflineAudioContext renders to a buffer, not to the speakers)
    let t = tees.get(this); if (t) return t;
    t = this.createGain(); t.connect(real); tees.set(this, t); R.ctxs++;
    try {
      if (!R.ctx) {
        R.ctx = this; R.mix = this.createGain(); t.connect(R.mix);
        const ms = this.createMediaStreamDestination(); R.mix.connect(ms);
        const mr = R.mr = new MediaRecorder(ms.stream, { mimeType: 'audio/webm;codecs=opus', audioBitsPerSecond: 160000 });
        mr.ondataavailable = e => { if (e.data.size) R.chunks.push(e.data); };
        mr.onstart = () => { R.startEpoch = Date.now(); };
        mr.onerror = e => note(e.error || e);
        mr.start(1000);
      } else {
        const ms = this.createMediaStreamDestination(); t.connect(ms);
        R.ctx.createMediaStreamSource(ms.stream).connect(R.mix);
      }
      R.joined++;
    } catch (e) { note('context ' + R.ctxs + ': ' + e); }
    return t; } });
  const play0 = HTMLMediaElement.prototype.play, routed = new WeakSet();
  HTMLMediaElement.prototype.play = function () {
    try { if (!routed.has(this)) { routed.add(this);
      const C = R.ctx || new AudioContext(); const out = C.destination; C.resume?.();
      C.createMediaElementSource(this).connect(out); } } catch (e) { note('media: ' + e); }
    return play0.apply(this, arguments); };
})()`;

// A 2 px element moved every frame: a page that does not repaint gives no screencast frames otherwise.
const PULSE_JS = `(() => { const go = () => { const d = document.createElement('div');
  d.style.cssText = 'position:fixed;right:0;bottom:0;width:2px;height:2px;background:#000;opacity:.02;z-index:2147483647;pointer-events:none';
  document.documentElement.append(d); let k = 0; const f = () => { d.style.right = (k++ % 2) + 'px'; requestAnimationFrame(f); }; f(); };
  if (document.documentElement) go(); else document.addEventListener('DOMContentLoaded', go); })()`;

// localStorage set before the page's scripts; keys the page already has are left alone.
const storageJs = store => `(() => { const S = ${JSON.stringify(store)};
  for (const k in S) try { if (localStorage.getItem(k) == null) localStorage.setItem(k, typeof S[k] === 'string' ? S[k] : JSON.stringify(S[k])); } catch {} })()`;

async function runAction(pg, a, touch) {
  if (a.click) await pg.click(a.click, { timeout: 2000 });
  if (a.tap) await (touch ? pg.touchscreen.tap(...a.tap) : pg.mouse.click(...a.tap));
  if (a.key) {
    if (a.hold) { await pg.keyboard.down(a.key); setTimeout(() => pg.keyboard.up(a.key).catch(() => {}), a.hold * 1000); }
    else await pg.keyboard.press(a.key);
  }
  if (a.js) await pg.evaluate(a.js);
}

const sample = (pg, probe) => pg.evaluate(e => { try { const v = (0, eval)(e); return v === undefined ? null : v; } catch (x) { return String(x); } }, probe)
  .catch(e => String(e.message || e).split('\n')[0]);

// The clap: magenta over the whole page and a 3 kHz beep of 0.4 s at the same moment, measured afterwards.
const CLAP_JS = () => {
  const C = window.__rec?.ctx, d = document.createElement('div');
  d.style.cssText = 'position:fixed;inset:0;background:#ff00ff;z-index:2147483647';
  document.documentElement.append(d); setTimeout(() => d.remove(), 400);
  if (C) { const o = C.createOscillator(), g = C.createGain(); o.frequency.value = 3000; g.gain.value = 0.6; o.connect(g).connect(C.destination); o.start(); o.stop(C.currentTime + 0.4); }
};

function ff(args) {
  execFileSync('ffmpeg', ['-y', '-hide_banner', '-loglevel', 'error', ...args], { maxBuffer: 1 << 28, stdio: ['ignore', 'pipe', 'inherit'] });
}

// The mean and max level of the file's sound in dB (numbers; -inf for digital silence), or null when unknown.
function level(out) {
  const r = spawnSync('ffmpeg', ['-hide_banner', '-i', out, '-vn', '-af', 'volumedetect', '-f', 'null', '-'], { encoding: 'utf8', maxBuffer: 1 << 26 });
  const m = (r.stderr || '').match(/mean_volume: (-?(?:[\d.]+|inf)) dB[\s\S]*max_volume: (-?(?:[\d.]+|inf)) dB/);
  return m ? { mean: Number(m[1].replace('inf', 'Infinity')), max: Number(m[2].replace('inf', 'Infinity')) } : null;
}
const dB = v => Number.isFinite(v) ? String(v) : '-inf';
const levelText = l => l ? `mean ${dB(l.mean)} dB / max ${dB(l.max)} dB` : 'volume unknown';

// --min-level: a number in dB (at most 0), or "off"; undefined gives MIN_LEVEL.
function parseMinLevel(v) {
  if (v === undefined) return MIN_LEVEL;
  if (v === 'off') return null;
  const n = Number(v);
  if (v === '' || !Number.isFinite(n) || n > 0) badArg(`--min-level must be a level in dB (at most 0) or off, got "${v}"`);
  return n;
}

// The refusal line for a take whose captured sound is quieter than min, else null (no limit, no level, or loud enough).
function silentTake(l, min) {
  if (min == null || !l || !(l.mean < min)) return null;
  return `REFUSED: the take is silent: mean ${dB(l.mean)} dB is under --min-level ${min} dB. The page's sound went where the recorder did not hear it ` +
    '(a second AudioContext, a muted channel, a sound that never loaded). Find out why and record again; the files are kept for a look, ' +
    'do not cut them. --min-level off records a page that is meant to be quiet.';
}

// The first magenta frame vs the onset of the 3 kHz band in the result.
function measureClap(out) {
  const raw = execFileSync('ffmpeg', ['-loglevel', 'error', '-i', out, '-vf', 'scale=32:18', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], { maxBuffer: 1 << 30 });
  const N = 32 * 18 * 3;
  let vt = null;
  for (let f = 0; f * N < raw.length && vt == null; f++) {
    let m = 0;
    for (let i = f * N; i < (f + 1) * N; i += 3) if (raw[i] > 200 && raw[i + 1] < 90 && raw[i + 2] > 200) m++;
    if (m > 32 * 18 * 0.5) vt = f / FPS;
  }
  const a = execFileSync('ffmpeg', ['-loglevel', 'error', '-i', out, '-af', 'highpass=f=2850,lowpass=f=3150,highpass=f=2850,lowpass=f=3150',
    '-f', 's16le', '-ac', '1', '-ar', '8000', '-'], { maxBuffer: 1 << 30 });
  const rms = [];
  for (let i = 0; i + 160 <= a.length; i += 160) { let q = 0; for (let k = 0; k < 80; k++) { const x = a.readInt16LE(i + k * 2); q += x * x; } rms.push(Math.sqrt(q / 80)); }
  const pk = Math.max(0, ...rms), at = pk > 0 ? rms.findIndex(r => r > pk * 0.4) * 0.01 : null;
  if (vt == null || at == null) return console.log(`clap: NOT FOUND (picture ${vt == null ? 'no magenta frame' : vt.toFixed(3) + ' s'} · sound ${at == null ? 'no 3 kHz' : at.toFixed(3) + ' s'})`);
  console.log(`clap: picture ${vt.toFixed(3)} s · sound ${at.toFixed(3)} s · the sound is ${Math.abs((at - vt) * 1000).toFixed(0)} ms ${at >= vt ? 'late' : 'early'}`);
}

// Pulls the recorded webm out of the page in 1 MB slices (one evaluate cannot carry a long recording).
async function pullAudio(pg, file) {
  const len = await pg.evaluate(async () => {
    const R = window.__rec; if (!R?.mr) return -1;
    if (R.mr.state !== 'inactive') { const s = new Promise(r => { R.mr.onstop = r; }); R.mr.stop(); await s; }
    const b = new Blob(R.chunks, { type: 'audio/webm' });
    R.b64 = await new Promise(r => { const f = new FileReader(); f.onload = () => r(String(f.result).split(',')[1] || ''); f.readAsDataURL(b); });
    return R.b64.length;
  }).catch(() => -1);
  if (len <= 0) return null;
  const parts = [];
  for (let i = 0; i < len; i += 1 << 20) parts.push(await pg.evaluate(([a, z]) => window.__rec.b64.slice(a, z), [i, i + (1 << 20)]));
  fs.writeFileSync(file, Buffer.from(parts.join(''), 'base64'));
  return (await pg.evaluate(() => window.__rec.startEpoch)) / 1000;
}

async function main() {
  const o = parseArgs(process.argv.slice(2));
  if (!o.url) badArg('--url <URL|/path> is required');
  if (!o.out || !o.out.endsWith('.mp4')) badArg('--out rec/<name>.mp4 is required');
  const mode = o.mode || 'cdp';
  if (!['cdp', 'playwright'].includes(mode)) fail(`--mode must be cdp or playwright, got "${mode}"`);
  const secs = num(o.secs, 40, 'secs'), warm = num(o.warm, 3, 'warm'), probeEvery = num(o['probe-every'], 0.5, 'probe-every');
  const vw = Math.round(num(o.vw, 960, 'vw')), vh = Math.round(num(o.vh, 540, 'vh')), dpr = num(o.dpr, 2, 'dpr'), port = parsePort(o.port);
  if (secs <= 0 || vw <= 0 || vh <= 0 || dpr <= 0 || probeEvery <= 0) fail('--secs, --vw, --vh, --dpr and --probe-every must be > 0');
  const actions = jsonArg(o.actions, 'actions') || [], store = jsonArg(o.storage, 'storage');
  if (!Array.isArray(actions) || actions.some(a => !a || typeof a.t !== 'number')) fail('--actions must be a JSON array of {t, click|key|tap|js}');
  const touch = !!o.touch, probe = o.probe || null, out = path.resolve(o.out), minLevel = parseMinLevel(o['min-level']);

  const local = o.url.startsWith('/');
  if (port === 'auto' && (!o.serve || !local)) badArg('--port auto needs --serve <dir> and a "/path" --url');
  if (o['reuse-server'] && (!o.serve || port === 'auto')) badArg('--reuse-server needs --serve <dir> and a fixed --port');
  if (!local) checkLocal(o.url, o['allow-remote']);
  const site = await serve(o.serve, port, !!o['reuse-server']);
  // (the URL is built only now: --port auto knows its port once the server listens)
  const url = local ? `http://127.0.0.1:${site.port}${o.url}` : o.url;
  if (url.startsWith('http://127.0.0.1:' + site.port) && !(await answers(site.port))) fail(`nothing answers on port ${site.port}; pass --serve <dir> or start the app`);

  fs.mkdirSync(path.dirname(out), { recursive: true });
  const work = out.replace(/\.mp4$/, '_frames');
  fs.rmSync(work, { recursive: true, force: true });
  fs.mkdirSync(work, { recursive: true });

  owned.release = await recordSlot();
  const { chromium } = playwright();
  const executablePath = o.chrome || process.env.CHROME || undefined;
  // (without the window size the screencast is cut to the default window; without the scale it is 1×)
  const browser = await chromium.launch({ executablePath, headless: true,
    args: ['--autoplay-policy=no-user-gesture-required', `--window-size=${vw},${vh}`, `--force-device-scale-factor=${dpr}`] });
  const recordVideo = mode === 'playwright' ? { dir: work, size: { width: vw, height: vh } } : undefined;
  const ctx = await browser.newContext({ viewport: { width: vw, height: vh }, deviceScaleFactor: dpr, hasTouch: touch, isMobile: touch, recordVideo });
  const pg = await ctx.newPage(), pageEpoch = Date.now() / 1000, errs = [];
  pg.on('pageerror', e => errs.push(String(e.message || e).slice(0, 200)));
  // ("Failed to load resource" lines are left to the request watcher, which names the URL)
  pg.on('console', m => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errs.push('console: ' + m.text().slice(0, 200)); });
  const requests = watchRequests(pg, url);
  if (mode === 'cdp') await pg.addInitScript({ content: TEE_JS });
  if (o.pulse) await pg.addInitScript({ content: PULSE_JS });
  if (store) await pg.addInitScript({ content: storageJs(store) });

  const frames = [];
  let cdp = null, n = 0, rec = false;
  if (mode === 'cdp') {
    cdp = await ctx.newCDPSession(pg);
    cdp.on('Page.screencastFrame', f => {
      cdp.send('Page.screencastFrameAck', { sessionId: f.sessionId }).catch(() => {});
      if (!rec) return;
      const file = path.join(work, `f${String(n++).padStart(6, '0')}.jpg`);
      fs.writeFileSync(file, Buffer.from(f.data, 'base64'));
      frames.push({ file, t: f.metadata.timestamp });
    });
  }
  console.log(`record ${url} · ${secs} s · ${vw}x${vh}@${dpr} · ${mode}`);
  await pg.goto(url, { waitUntil: 'load' });
  // No click here: a click would press whatever sits in the middle (a menu becomes a started game). The autoplay
  // flag lets contexts run without a gesture; a page that needs one gets it from an explicit --actions click.
  await sleep(warm * 1000);
  if (mode === 'cdp') {
    await pg.evaluate(() => window.__rec?.ctx?.state === 'suspended' && window.__rec.ctx.resume()).catch(() => {});
    await cdp.send('Page.startScreencast', { format: 'jpeg', quality: 85, maxWidth: Math.round(vw * dpr), maxHeight: Math.round(vh * dpr), everyNthFrame: 1 });
  }
  rec = true;
  const t0 = Date.now() / 1000, raw = [], todo = [...actions].sort((a, b) => a.t - b.t);
  let clapped = !o.clap, nextProbe = 0;
  while (Date.now() / 1000 - t0 < secs) {
    const now = Date.now() / 1000 - t0;
    while (todo.length && now >= todo[0].t) {
      const a = todo.shift();
      try { await runAction(pg, a, touch); } catch (e) { errs.push(`action ${JSON.stringify(a)}: ${String(e.message || e).split('\n')[0]}`); }
    }
    if (!clapped && now > secs / 2) { clapped = true; await pg.evaluate(CLAP_JS).catch(e => errs.push('clap: ' + e.message)); }
    if (probe && now >= nextProbe) { nextProbe = Math.max(nextProbe + probeEvery, now); const e = Date.now() / 1000; raw.push({ e, s: await sample(pg, probe) }); }
    await sleep(20);
  }
  rec = false;
  const recSecs = Date.now() / 1000 - t0;   // (a slow action, e.g. a click on a missing element, stretches the loop past secs)
  if (cdp) await cdp.send('Page.stopScreencast').catch(() => {});
  const audio = out.replace(/\.mp4$/, '_audio.webm');
  const aStart = mode === 'cdp' ? await pullAudio(pg, audio) : null;
  const recInfo = mode === 'cdp' ? await pg.evaluate(() => { const R = window.__rec; return R ? { ctxs: R.ctxs, joined: R.joined, err: R.err, state: R.ctx?.state ?? null } : null; }).catch(() => null) : null;
  const video = mode === 'playwright' ? pg.video() : null;
  requests.stop();
  await ctx.close();
  await browser.close();
  await closeServer();
  cleanup();

  let meta;
  if (mode === 'cdp') meta = encodeCdp({ frames, work, out, audio, aStart, t0, secs, recSecs, pulse: o.pulse });
  else meta = encodePlaywright({ file: await video.path(), out, secs, pageEpoch, t0 });
  const v0 = meta.v0;
  delete meta.v0;
  const log = raw.map(x => ({ t: +(x.e - v0).toFixed(3), s: x.s }));
  // At most 20 errors: the request lines (at most 10) keep their place, the page errors fill the rest.
  const reqLines = requests.lines(), errors = [...errs.slice(0, 20 - reqLines.length), ...reqLines];
  const full = { url, secs, viewport: `${vw}x${vh}@${dpr}`, frameSize: meta.frameSize, touch, frames: meta.frames, fps: meta.fps,
    audio: aStart != null, firstFrameDelay: meta.firstFrameDelay, audioShift: meta.audioShift, rec: recInfo, errors, log };
  fs.writeFileSync(out.replace(/\.mp4$/, '.json'), JSON.stringify(full, null, 1));
  fs.rmSync(work, { recursive: true, force: true });
  fs.rmSync(audio, { force: true });

  const lvl = aStart != null ? level(out) : null;
  const sound = aStart != null ? `audio recording starts ${full.audioShift} s from the first frame (incl. -0.05 s recorder lag; negative = before it; sync is checked by --clap), ${levelText(lvl)}`
    : mode === 'playwright' ? 'audio NONE (mode playwright records no sound)' : `audio NONE ${JSON.stringify(recInfo)}`;
  console.log(`${out} · ${full.frames} frames (${full.fps} fps) · ${sound} · ${errs.length} page errors · ${requests.count()} failed requests`);
  if (recInfo && recInfo.joined < recInfo.ctxs) console.log(`WARNING: audio from ${recInfo.joined} of ${recInfo.ctxs} contexts (${recInfo.err})`);
  if (mode === 'cdp' && aStart == null) console.log('WARNING: audio NONE — the page made no AudioContext and played no media element');
  for (const e of [...errs.slice(0, 5), ...reqLines.slice(0, 5)]) console.log('  error: ' + e);
  if (o.clap) {
    if (aStart != null) measureClap(out);
    else console.log('clap: SKIPPED (no audio stream)');
  }
  const refused = silentTake(lvl, minLevel);
  if (refused) { console.log(refused); process.exitCode = 1; }
}

// The warning for a static page: without --pulse the screencast sends only what repaints, so frames / recorded seconds is low
// (recSecs is the measured length of the recording, not the requested --secs).
function lowFpsWarning(count, recSecs, pulse) {
  const fps = count / Math.max(1e-3, recSecs);
  if (pulse || fps >= LOW_FPS_WARN) return null;
  return `warning: ${count} frames in ${recSecs.toFixed(1)} s (${fps.toFixed(1)} fps): a static page records few frames; pass --pulse for a steady frame rate`;
}

// Every JPEG lasts until the next one: a variable-rate stream → 30 fps constant; the sound is placed by its start epoch.
function encodeCdp({ frames, work, out, audio, aStart, t0, secs, recSecs, pulse }) {
  if (frames.length < 2) fail(`only ${frames.length} screencast frames; a page that does not repaint needs --pulse`, 1);
  const slow = lowFpsWarning(frames.length, recSecs, pulse);
  if (slow) console.error(slow);
  const frameSize = execFileSync('ffprobe', ['-v', 'error', '-show_entries', 'stream=width,height', '-of', 'csv=p=0', frames[0].file]).toString().trim();
  const quote = p => `'${p.replace(/'/g, "'\\''")}'`;   // (ffmpeg concat quoting, as the tutorial's assemble.py)
  const list = frames.map((f, i) => `file ${quote(f.file)}\nduration ${((frames[i + 1]?.t ?? t0 + secs) - f.t).toFixed(4)}`).join('\n') + `\nfile ${quote(frames.at(-1).file)}\n`;
  fs.writeFileSync(path.join(work, 'list.txt'), list);
  // (the JPEGs are full range: convert to limited-range yuv420p, as every other piece of the build)
  const v0 = frames[0].t, vf = `scale=trunc(iw/2)*2:trunc(ih/2)*2:in_range=pc:out_range=tv,fps=${FPS},format=yuv420p`;
  const shift = aStart != null ? aStart - v0 - 0.05 : 0;   // −50 ms: the recorder's lag measured with --clap
  const af = (shift >= 0 ? `adelay=${Math.round(shift * 1000)}:all=1` : `atrim=start=${(-shift).toFixed(3)},asetpts=PTS-STARTPTS`) +
    ',aresample=48000:async=1000:first_pts=0,apad';   // (async: a recording with gaps in its sound is filled, not shifted)
  // No sound captured → no audio stream at all (not a silent one): build then treats the clip as having no source bed.
  const sound = aStart != null
    ? ['-i', audio, '-filter_complex', `[0:v]${vf}[v];[1:a]${af},aformat=channel_layouts=stereo[a]`, '-map', '[v]', '-map', '[a]', '-c:a', 'aac', '-b:a', '192k']
    : ['-vf', vf, '-map', '0:v', '-an'];
  ff(['-f', 'concat', '-safe', '0', '-i', path.join(work, 'list.txt'), ...sound,
    '-t', String(secs), '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '16', '-pix_fmt', 'yuv420p', '-color_range', 'tv', '-movflags', '+faststart', out]);
  const fps = +(frames.length / Math.max(1e-3, frames.at(-1).t - v0)).toFixed(1);
  return { v0, frameSize, frames: frames.length, fps, firstFrameDelay: +(v0 - t0).toFixed(3), audioShift: aStart != null ? +shift.toFixed(3) : null };
}

// recordVideo starts with the page, so the recording's second 0 is the page's creation (wall clock only).
function encodePlaywright({ file, out, secs, pageEpoch, t0 }) {
  const skip = Math.max(0, t0 - pageEpoch);
  ff(['-ss', skip.toFixed(3), '-i', file, '-map', '0:v', '-an', '-t', String(secs),
    // (fps start_time=0 + tpad: the first frame after the seek lands at 0 instead of one frame late, and the last is held to secs)
    '-vf', `scale=trunc(iw/2)*2:trunc(ih/2)*2:out_range=tv,fps=${FPS}:start_time=0,tpad=stop_mode=clone:stop_duration=1,format=yuv420p`,
    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '16', '-pix_fmt', 'yuv420p', '-color_range', 'tv', '-movflags', '+faststart', out]);
  const frameSize = execFileSync('ffprobe', ['-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height', '-of', 'csv=p=0', out]).toString().trim();
  const frames = Number(execFileSync('ffprobe', ['-v', 'error', '-select_streams', 'v:0', '-count_packets', '-show_entries', 'stream=nb_read_packets', '-of', 'csv=p=0', out]).toString().trim());
  return { v0: t0, frameSize, frames, fps: FPS, firstFrameDelay: null, audioShift: null };
}

if (require.main === module) {
  process.on('exit', cleanup);
  for (const [sig, code] of [['SIGINT', 130], ['SIGTERM', 143]]) process.on(sig, () => { cleanup(); process.exit(code); });
  main().catch(e => fail(e.stack || String(e), 1));
} else {
  // (for tests: the server, the port rules and the request watcher, without Playwright)
  module.exports = { BACKLOG, LOW_FPS_WARN, MIN_LEVEL, lowFpsWarning, parseMinLevel, silentTake, level, TYPES, staticHandler, startServer, answers, parsePort, serve, watchRequests, closeServer };
}
