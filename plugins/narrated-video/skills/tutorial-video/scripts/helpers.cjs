// Actions the chapter modules use, plus the start-up steps record.cjs and cards.cjs share.
// rt is the recording state that record.cjs fills: page, browser, newContext, hooks, BASE, DIR, beats, dur, captions, log, t0.
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');

const sleep = ms => new Promise(r => setTimeout(r, ms));
// getByRole('dialog') timed out on some apps; this selector also finds alert dialogs and a native <dialog>.
const DIALOG = '[role=dialog],[role=alertdialog],dialog[open]';

// Finds the nth match of needle in el's text; returns its rect and, when select is set, selects it.
// It runs inside the page through evaluate, so it may not call anything defined outside it.
function findText(el, [needle, nth, select]) {
  const hits = [];
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node && hits.length <= nth; node = walker.nextNode()) {
    for (let i = node.data.indexOf(needle); i >= 0; i = node.data.indexOf(needle, i + 1)) hits.push([node, i]);
  }
  if (!hits[nth]) return null;
  const [node, i] = hits[nth];
  const r = document.createRange(); r.setStart(node, i); r.setEnd(node, i + needle.length);
  if (select) { el.focus(); const s = window.getSelection(); s.removeAllRanges(); s.addRange(r); }
  const b = r.getBoundingClientRect();
  return { x: b.x, y: b.y, width: b.width, height: b.height };
}

function pointer(rt) {
  async function center(loc) {
    await loc.scrollIntoViewIfNeeded();
    const b = await loc.boundingBox();
    return { x: b.x + b.width / 2, y: b.y + b.height / 2, b };
  }
  async function move(loc) {
    const { x, y } = await center(loc);
    await rt.page.mouse.move(x, y, { steps: 35 });
    await sleep(350);
  }
  async function click(loc) { await move(loc); await loc.click(); await sleep(600); }
  async function typeSlow(text) { await rt.page.keyboard.type(text, { delay: 110 }); }
  return { center, move, click, typeSlow };
}

function light(rt) {
  async function spotRect(r, pad = 8) {
    await rt.page.evaluate(([r, p]) => window.__demo.spot(r, p), [r, pad]);
    await sleep(500);
  }
  async function spot(loc, pad = 8) { await spotRect(loc ? await loc.boundingBox() : null, pad); }
  async function union(locs) {
    const bs = [];
    for (const l of locs) bs.push(await l.boundingBox());
    const x = Math.min(...bs.map(b => b.x)), y = Math.min(...bs.map(b => b.y));
    const x2 = Math.max(...bs.map(b => b.x + b.width)), y2 = Math.max(...bs.map(b => b.y + b.height));
    return { x, y, width: x2 - x, height: y2 - y };
  }
  // Zooms the zoom_target of beats.json on loc; zoom(null) zooms out. Zoom out before zooming on another element.
  async function zoom(loc, scale) {
    const b = loc ? await loc.boundingBox() : null;
    await rt.page.evaluate(([r, s]) => window.__demo.zoom(r, s), [b, scale]);
    await sleep(1000);
  }
  return { spot, spotRect, union, zoom };
}

function timing(rt) {
  // A chapter without a title card shows its title inside the page for the whole of its first line.
  const caption = c => rt.page.evaluate(x => window.__demo.caption(x), c);
  // Waits until the line's audio has ended plus 0.9 s, so the recording itself carries the sync.
  async function beat(id, fn) {
    const start = Date.now();
    const entry = { id, t: (start - rt.t0) / 1000 };
    rt.log.push(entry);
    if (rt.dur[id] === undefined) throw new Error('no audio for ' + id);
    const title = rt.captions[id];
    if (title) await caption(title);
    await fn();
    // The last line of a chapter is cut after its voice; the cut must not fall before its actions end.
    entry.done = (Date.now() - rt.t0) / 1000;
    const left = rt.dur[id] * 1000 + 900 - (Date.now() - start);
    if (left > 0) await sleep(left);
    if (title) await caption(null);
  }
  return { beat };
}

function text() {
  async function selectText(editorLoc, needle, nth = 0) {
    if (!(await editorLoc.evaluate(findText, [needle, nth, true]))) throw new Error('no text ' + needle);
    await sleep(300);
  }
  const textRect = (editorLoc, needle, nth = 0) => editorLoc.evaluate(findText, [needle, nth, false]);
  // Rich-text paste without the system clipboard: editors such as ProseMirror read clipboardData from the paste event.
  async function pasteHtml(editorLoc, html, plain) {
    await editorLoc.evaluate((el, [html, plain]) => {
      el.focus();
      const dt = new DataTransfer(); dt.setData('text/html', html); dt.setData('text/plain', plain);
      el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
    }, [html, plain]);
    await sleep(1200);
  }
  return { selectText, textRect, pasteHtml };
}

function controls(rt, { move }, { spot }) {
  // A native <select> never opens in a headless recording, so it is lit and changed in place.
  async function selectOption(loc, option) {
    await move(loc); await spot(loc, 6);
    await loc.selectOption(option); await sleep(900);
    await spot(null);
  }
  async function pressKey(loc, key, times = 1) {
    await move(loc); await loc.focus();
    for (let i = 0; i < times; i++) { await rt.page.keyboard.press(key); await sleep(900); }
  }
  // Playwright's dragTo fires the HTML5 drag events. targetPosition is relative to the target's box;
  // in a sortable list a small y (e.g. {x: 40, y: 4}) drops on the upper half of a row, which usually means "before".
  async function dragTo(handle, target, targetPosition) {
    await move(handle);
    await handle.dragTo(target, { ...(targetPosition ? { targetPosition } : {}), steps: 25 });
    await move(target); await sleep(900);
  }
  return { selectOption, pressKey, dragTo };
}

function helpers(rt) {
  const p = pointer(rt);
  const l = light(rt);
  return {
    // A getter: the chapters module is built before the page exists, so use h.page, not a copy of it.
    get page() { return rt.page; },
    rt, sleep, fs, path, DIALOG, findText,
    ...p, ...l, ...timing(rt), ...text(), ...controls(rt, p, l),
  };
}

// --- start-up shared by record.cjs and cards.cjs ---

function fail(msg) { console.error(msg); process.exit(2); }

// Every output goes under VIDEO_DIR; there is no default, so a run never writes into the cwd by accident.
function videoDir() {
  if (!process.env.VIDEO_DIR) fail('set VIDEO_DIR to the video work directory (it holds beats.json)');
  return path.resolve(process.env.VIDEO_DIR);
}

// beats.json has one validator, in assemble.py; a non-zero exit stops here with its messages already printed.
function checkBeats(dir) {
  try {
    execFileSync('python3', [path.join(__dirname, 'assemble.py'), 'check'], { stdio: 'inherit', env: { ...process.env, VIDEO_DIR: dir } });
  } catch (e) {
    if (e.code === 'ENOENT') fail('python3 not found; it runs assemble.py check');
    process.exit(typeof e.status === 'number' && e.status !== 0 ? e.status : 2);
  }
  return JSON.parse(fs.readFileSync(path.join(dir, 'beats.json'), 'utf8'));
}

// Playwright comes from a dir of the user's choice, never from the target app's tree.
function playwright() {
  const paths = [process.env.PLAYWRIGHT_DIR, process.cwd(), __dirname].filter(Boolean);
  try {
    return require(require.resolve('playwright', { paths }));
  } catch {
    return fail(`playwright not found in ${paths.join(', ')}; install it, e.g. npm install --prefix "$VIDEO_DIR/.node" playwright, ` +
      'then set PLAYWRIGHT_DIR="$VIDEO_DIR/.node"');
  }
}

// Video size with the defaults of the beats.json schema.
const videoSize = beats => ({ width: beats.video?.width || 1280, height: beats.video?.height || 720 });

module.exports = helpers;
module.exports.startup = { fail, videoDir, checkBeats, playwright, videoSize };
