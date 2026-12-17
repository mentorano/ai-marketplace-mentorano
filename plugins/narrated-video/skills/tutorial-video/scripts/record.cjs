// Records one chapter of the video: node record.cjs <chapter>. The chapters come from the module in CHAPTERS.
const path = require('path');
const fs = require('fs');
const { execFileSync } = require('child_process');
const helpers = require('./helpers.cjs');
const { fail, videoDir, checkBeats, playwright, videoSize } = helpers.startup;

const chapter = process.argv[2];
if (!chapter) fail('usage: node record.cjs <chapter>');
// The id names a folder that is deleted before each run, so it must be a plain filename stem.
if (!/^[A-Za-z0-9][A-Za-z0-9_-]*$/.test(chapter)) fail(`chapter "${chapter}" must match ^[A-Za-z0-9][A-Za-z0-9_-]*$`);
const DIR = videoDir();
const beats = checkBeats(DIR);
const { chromium } = playwright();

// A recording drives a real app; by default it only talks to this machine, so it never acts on a live system by accident.
function localBase(url) {
  if (!url) fail('set APP_BASE to the app URL, e.g. http://localhost:<port> or file:///path/to/page.html');
  if (process.env.ALLOW_REMOTE === '1') return url;
  let u = null;
  try { u = new URL(url); } catch { /* reported below */ }
  if (u && u.protocol === 'file:') return url;
  if (u && u.protocol === 'http:' && (u.hostname === 'localhost' || u.hostname === '127.0.0.1')) return url;
  return fail(`APP_BASE must be http://localhost:<port>, http://127.0.0.1:<port> or file://, got "${url}"; set ALLOW_REMOTE=1 to record another host`);
}

const BASE = localBase(process.env.APP_BASE);
const CHAPTERS = path.resolve(process.env.CHAPTERS || path.join(DIR, 'chapters.cjs'));
const { width: W, height: H } = videoSize(beats);

// Audio is found by the beat ids of beats.json, not by a filename pattern.
function audioDurations() {
  const dur = {};
  for (const id of beats.chapters.flatMap(c => c.beats.map(b => b.id))) {
    const f = path.join(DIR, 'audio', id + '.wav');
    if (!fs.existsSync(f)) continue;
    const out = execFileSync('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', f]).toString();
    dur[id] = parseFloat(out);
  }
  return dur;
}

function videoLength(file) {
  try {
    return parseFloat(execFileSync('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', file]).toString()) || null;
  } catch { return null; }
}

// First line id → title, for the chapters marked "card": false.
function captions() {
  const chapters = beats.chapters.filter(c => c.card === false);
  return Object.fromEntries(chapters.map(c => [c.beats[0].id, { title: c.title, subtitle: c.subtitle || '', top: c.caption_top, left: c.caption_left }]));
}

const overlayConfig = { brand: beats.brand || {}, zoom_target: beats.zoom_target || null, width: W, height: H };
// One init script: Playwright does not define the order of several, and the overlay reads its config on start.
const overlayScript = `window.__demoConfig = ${JSON.stringify(overlayConfig)};\n` + fs.readFileSync(path.join(__dirname, 'overlay.js'), 'utf8');

// Every context gets the overlay and the module's setupContext; cookies and storage are per context.
async function newContext(browser, hooks, options) {
  const ctx = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: 1, locale: beats.language || 'en-US', ...options });
  await ctx.addInitScript({ content: overlayScript });
  if (hooks.setupContext) await hooks.setupContext(ctx);
  return ctx;
}

// Page errors, console errors and HTTP responses >= 400, minus the ones the module expects.
function watchErrors(page, expected) {
  const errors = [];
  const add = msg => { if (!expected.some(re => re.test(msg))) errors.push(msg); };
  page.on('pageerror', e => add(String(e.message || e).slice(0, 200)));
  page.on('console', m => { if (m.type() === 'error') add(m.text().slice(0, 200)); });
  page.on('response', r => { if (r.status() >= 400) add(`${r.status()} ${r.request().method()} ${r.url()}`); });
  return errors;
}

const pause = ms => new Promise(r => setTimeout(r, ms));

async function play(rt, chapters, dir) {
  try {
    const run = await chapters[chapter]();
    await pause(600);
    await run();
    await pause(800);
    return null;
  } catch (e) {
    console.log('ERROR', String(e.message || e).split('\n')[0]);
    await rt.page.screenshot({ path: path.join(dir, 'error.png') }).catch(() => {});
    return e;
  }
}

(async () => {
  const raw = path.join(DIR, 'raw');
  const dir = path.join(raw, chapter);
  if (path.dirname(dir) !== raw) fail(`chapter "${chapter}" leaves ${raw}`);
  // An old timeline must never outlive a failed run, so the chapter's folder goes first.
  fs.rmSync(dir, { recursive: true, force: true }); fs.mkdirSync(dir, { recursive: true });
  const rt = { BASE, DIR, beats, log: [] };

  // Every failure from here on still writes timeline.json with complete: false.
  let err = null, errors = [], video = null, ctx = null, browser = null;
  try {
    rt.dur = audioDurations(); rt.captions = captions();
    // The module is built before the page exists; helpers expose h.page as a getter.
    const mod = require(CHAPTERS)(helpers(rt));
    const hooks = (mod && mod.hooks) || {};
    const chapters = (mod && mod.chapters) || {};
    if (typeof chapters[chapter] !== 'function') throw new Error(`no chapter "${chapter}" in ${CHAPTERS} (module.exports = h => ({hooks, chapters}))`);
    rt.hooks = hooks;
    browser = await chromium.launch();
    rt.browser = browser;
    // A second context, e.g. a colleague in another session; the caller logs it in with hooks.login if needed.
    rt.newContext = (options = {}) => newContext(browser, hooks, options);
    ctx = await newContext(browser, hooks, { recordVideo: { dir, size: { width: W, height: H } } });
    rt.page = await ctx.newPage();
    // Beat times are seconds into the video file, which starts with the page.
    rt.t0 = Date.now();
    video = rt.page.video();
    errors = watchErrors(rt.page, hooks.expectedErrors || []);
    if (hooks.login) await hooks.login(rt.page, ctx);
    err = await play(rt, chapters, dir);
    // An error the module does not expect fails the chapter, even when its body finished.
    if (!err && errors.length) {
      console.log('ERROR unexpected page errors:', errors.length);
      await rt.page.screenshot({ path: path.join(dir, 'error.png') }).catch(() => {});
    }
  } catch (e) {
    console.log('ERROR', String(e.message || e).split('\n')[0]);
    if (rt.page) await rt.page.screenshot({ path: path.join(dir, 'error.png') }).catch(() => {});
    err = e;
  }
  const end = rt.t0 ? (Date.now() - rt.t0) / 1000 : 0;
  if (ctx) await ctx.close().catch(() => {});
  if (browser) await browser.close().catch(() => {});
  const vpath = video ? await video.path().catch(() => null) : null;
  // complete is the guard assemble.py trusts: the body returned, no unexpected error, every beat it started also finished.
  let complete = !err && errors.length === 0 && rt.log.every(b => typeof b.done === 'number');
  // On a cold browser start the video once came out 4.55 s shorter than the run, so every beat time was off.
  if (complete) {
    const len = videoLength(vpath);
    if (!(len >= end - 0.5)) {
      complete = false;
      errors.push(`video ${len == null ? 'unreadable' : len.toFixed(2) + ' s'} is shorter than the run ${end.toFixed(2)} s; record the chapter again`);
      console.log('ERROR', errors[errors.length - 1]);
    }
  }
  fs.writeFileSync(path.join(dir, 'timeline.json'), JSON.stringify({ video: vpath, end, complete, beats: rt.log, errors }, null, 1));
  console.log(JSON.stringify({ chapter, end, complete, beats: rt.log.length, errors }, null, 1));
  if (!complete) process.exit(1);
})();
