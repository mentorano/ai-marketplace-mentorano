// Renders a motion scene (an HTML page) to an mp4, frame by frame:
//
//   node render_scene.cjs <scene.html> <out.mp4> --secs D [--start 0] [--fps 30] [--width 1920 --height 1080] [--query "k=v&…"]
//        [--out-stem <name>]   (build.py passes the storyboard's out stem: its output files are not hashed either)
//
// The page sets window.__seek = t => void | Promise (draws the exact state at t seconds, canvas included) and
// window.__ready = true once its fonts and images are in. Frame k = 0 … round(D·fps)−1 shows scene time start + k/fps.
// Never a realtime capture: realtime drops frames on heavy scenes. The mp4 carries a silent AAC track, so every
// piece of the build has a sound stream.
// The page may load only files inside its own folder (file:), and data:/blob:. A request elsewhere is aborted and a
// local file that is missing is noted; either fails the render (exit 1) with no output left: the scene cache keys the
// scene's own folder, so a file from the internet or from ../ could change with no new render, and a missing image
// renders as a hole. Any other failure removes the partial mp4 too.
const path = require('path');
const fs = require('fs');
const { pathToFileURL, fileURLToPath } = require('url');
const { spawn, execFileSync } = require('child_process');

const fail = (msg, code = 2) => { console.error(`render_scene: ${msg}`); process.exit(code); };
const USAGE = 'usage: node render_scene.cjs <scene.html> <out.mp4> --secs D [--start 0] [--fps 30] [--width 1920 --height 1080] [--query "k=v&…"] [--out-stem <name>]';
const badArg = msg => { console.error(`render_scene: ${msg}\n${USAGE}`); process.exit(2); };

let outFile = null;           // (set once the output path is known: every failure after that removes a partial mp4)
const encoders = new Set();   // (running ffmpeg processes)
const LOCAL = new Set(['file:', 'data:', 'blob:', 'about:']);
// The real path of a file, symbolic links resolved; for a missing file, its nearest existing folder's real path plus the
// rest (on macOS /var is /private/var: a missing file must not look outside the scene's real folder).
function realPath(file) {
  let dir = path.resolve(file), rest = [];
  for (;;) {
    try { return path.join(fs.realpathSync(dir), ...rest); } catch { /* not there: one level up */ }
    const up = path.dirname(dir);
    if (up === dir) return path.resolve(file);
    rest.unshift(path.basename(dir));
    dir = up;
  }
}

// True for a path (relative to the scene folder) that build.py's tree_hash skips: a dot file or folder, a *.lock, or a
// folder of the tool's own outputs. A scene that loads one would not render again when it changes.
const OUT_DIRS = new Set(['tts', 'scenes-out']), OUT_DIR_ENDS = ['_pieces', '_work', '.review'];
const OUT_FILES = ['.mp4', '.voice.wav', '.source.wav', '.music.wav', '.manifest.json', '.timeline.json', '.md',
  '.sheet.jpg', '.said.txt', '.srt', '.review.json'];   // (build.py OUT_FILES: the files of the storyboard's out stem)
function unhashed(rel, outStem = null) {
  const parts = rel.split(path.sep), name = parts.at(-1);
  if (parts.some(p => p.startsWith('.')) || name.endsWith('.lock')) return true;
  if (outStem && OUT_FILES.some(e => name === outStem + e)) return true;
  return parts.slice(0, -1).some(d => OUT_DIRS.has(d) || OUT_DIR_ENDS.some(e => d.endsWith(e)));
}

// The problem with one request of the page, or null: an outside URL is "outside", a file outside `root` (the scene's
// folder, symbolic links resolved) is "outside the scene folder", a local one that failed is "missing".
function requestProblem(url, failed, root, outStem = null) {
  let u;
  try { u = new URL(url); } catch { return `bad URL ${url}`; }
  if (!LOCAL.has(u.protocol)) return `outside request ${url}`;
  if (u.protocol !== 'file:') return null;
  const file = fileURLToPath(u);
  if (root) {
    const rel = path.relative(root, realPath(file));
    if (rel === '..' || rel.startsWith('..' + path.sep) || path.isAbsolute(rel)) return `file outside the scene folder ${file}`;
    if (unhashed(rel, outStem)) return `file the scene cache does not hash ${file} (a dot name, a lock or a build output folder)`;
  }
  return failed ? `missing file ${file}` : null;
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
  const pos = [], o = {};
  if (argv.includes('--help') || argv.includes('-h')) { console.log(USAGE); process.exit(0); }
  for (let i = 0; i < argv.length; i++) {
    if (!argv[i].startsWith('--')) { pos.push(argv[i]); continue; }
    const k = argv[i].slice(2);
    if (!['secs', 'start', 'fps', 'width', 'height', 'query', 'out-stem'].includes(k)) badArg(`unknown option --${k}`);
    if (i + 1 >= argv.length) badArg(`--${k} needs a value`);
    o[k] = argv[++i];
  }
  if (pos.length !== 2) badArg(`expected <scene.html> <out.mp4>, got ${pos.length} paths`);
  const n = (k, d, ok) => {
    const x = o[k] == null ? d : Number(o[k]);
    if (x == null || !Number.isFinite(x) || !ok(x)) badArg(`--${k}: bad value "${o[k]}"`);
    return x;
  };
  return {
    html: path.resolve(pos[0]), out: path.resolve(pos[1]),
    secs: n('secs', null, x => x > 0), start: n('start', 0, x => x >= 0), fps: n('fps', 30, x => Number.isInteger(x) && x >= 1 && x <= 60),
    width: n('width', 1920, x => Number.isInteger(x) && x % 2 === 0 && x > 0), height: n('height', 1080, x => Number.isInteger(x) && x % 2 === 0 && x > 0),
    query: (o.query || '').replace(/^\?/, ''), outStem: o['out-stem'] || null,
  };
}

// The PNGs go to ffmpeg's stdin: a minute of 1080p PNG files would take gigabytes on disk.
function encoder(out, fps, frames) {
  const D = (frames / fps).toFixed(6);
  const ff = spawn('ffmpeg', ['-y', '-hide_banner', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', String(fps), '-c:v', 'png', '-i', '-',
    '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo', '-filter_complex', `[1:a]atrim=0:${D}[a]`, '-map', '0:v', '-map', '[a]',
    '-frames:v', String(frames), '-c:v', 'libx264', '-preset', 'medium', '-crf', '14', '-pix_fmt', 'yuv420p', '-r', String(fps),
    '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', out], { stdio: ['pipe', 'inherit', 'inherit'] });
  const done = new Promise((res, rej) => {
    ff.on('error', e => rej(new Error(`ffmpeg: ${e.message}`)));
    ff.on('close', code => (code === 0 ? res() : rej(new Error(`ffmpeg exited ${code}`))));
  });
  const write = buf => new Promise(res => { if (ff.stdin.write(buf)) res(); else ff.stdin.once('drain', res); });
  encoders.add(ff);
  done.finally(() => encoders.delete(ff)).catch(() => {});
  return { write, end: () => { ff.stdin.end(); return done; } };
}

async function main() {
  const a = parseArgs(process.argv.slice(2));
  if (!fs.existsSync(a.html)) fail(`${a.html}: no such file`);
  const N = Math.round(a.secs * a.fps);
  if (N < 1) fail(`--secs ${a.secs} at ${a.fps} fps is less than one frame`);
  fs.mkdirSync(path.dirname(a.out), { recursive: true });
  const t0 = Date.now();
  const { chromium } = playwright();
  const browser = await chromium.launch({ headless: true });
  const errs = [], problems = new Set(), root = fs.realpathSync(path.dirname(a.html));
  const tmpOut = path.join(path.dirname(a.out), `.${path.basename(a.out, '.mp4')}.${process.pid}.tmp.mp4`);
  outFile = tmpOut;   // (a failure removes only this; an earlier good a.out stays until the new one is whole)
  const refuse = () => {
    if (!problems.size) return;
    fail(`${[...problems].slice(0, 10).join('; ')}${problems.size > 10 ? `; +${problems.size - 10} more` : ''}: a scene loads only files ` +
      'inside its own folder (copy a library or a font next to the html); nothing was written', 1);
  };
  try {
    const ctx = await browser.newContext({ viewport: { width: a.width, height: a.height }, deviceScaleFactor: 1 });
    await ctx.route('**/*', route => {
      const bad = requestProblem(route.request().url(), false, root, a.outStem);
      if (bad) { problems.add(bad); return route.abort('blockedbyclient'); }
      return route.continue();
    });
    const pg = await ctx.newPage();
    pg.on('pageerror', e => errs.push(String(e.message || e).slice(0, 200)));
    pg.on('requestfailed', r => { const bad = requestProblem(r.url(), true, root, a.outStem); if (bad) problems.add(bad); });
    const url = pathToFileURL(a.html).href + (a.query ? '?' + a.query : '');
    await pg.goto(url, { waitUntil: 'load' });
    try {
      await pg.waitForFunction(() => window.__ready === true, null, { timeout: 20000 });
    } catch {
      fail(`window.__ready was not true after 20 s (${url})${errs.length ? '; page errors: ' + errs.join(' | ') : ''}`, 1);
    }
    if (!(await pg.evaluate(() => typeof window.__seek === 'function'))) fail('the page sets no window.__seek function', 1);
    const enc = encoder(tmpOut, a.fps, N);
    for (let k = 0; k < N; k++) {
      const t = a.start + k / a.fps;
      await pg.evaluate(async t => { await window.__seek(t); }, t);   // (the result is dropped: a GSAP seek returns the timeline object)
      await pg.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));   // (two frames: the seek is painted)
      await enc.write(await pg.screenshot({ type: 'png' }));
    }
    await enc.end();
    await pg.waitForLoadState('networkidle').catch(() => {});   // (a file requested by the last frame is checked too)
  } finally {
    await browser.close();
  }
  refuse();
  const got = Number(execFileSync('ffprobe', ['-v', 'error', '-select_streams', 'v:0', '-count_packets', '-show_entries', 'stream=nb_read_packets', '-of', 'csv=p=0', tmpOut]).toString().trim());
  if (got !== N) fail(`${a.out} has ${got} frames, expected ${N}`, 1);
  fs.renameSync(tmpOut, a.out);
  outFile = null;
  for (const e of errs.slice(0, 5)) console.log('  page error: ' + e);
  console.log(`${a.out} · ${N} frames · ${a.width}×${a.height} · ${a.fps} fps · rendered in ${((Date.now() - t0) / 1000).toFixed(1)} s`);
}

// On a failure: stop a running ffmpeg first (it would write the file again), then remove the partial mp4.
process.on('exit', code => {
  if (code === 0) return;
  for (const ff of encoders) try { ff.kill('SIGKILL'); } catch {}
  if (outFile) try { fs.rmSync(outFile, { force: true }); } catch {}
});
if (require.main === module) main().catch(e => fail(e.stack || String(e), 1));
else module.exports = { requestProblem, unhashed };   // (for tests, without Playwright)
