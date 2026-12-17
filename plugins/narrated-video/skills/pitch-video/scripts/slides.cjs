// Renders the stills of a pitch video, HTML → PNG, in one Chromium:
//
//   node slides.cjs <jobs.json>
//
// jobs.json: {"width", "height", "theme": {…storyboard theme…}, "jobs": [
//   {"kind": "slide", "out", "slide": {layout, kicker, title, sub, points, phone}, "img": "file:///…"},
//   {"kind": "slide-html", "out", "html": "/abs/slide.html"},
//   {"kind": "cap", "out", "cap": {text, kind, pos, arrow, from}},
//   {"kind": "note", "out", "note": {text, tone, pos, w, arrow}},
//   {"kind": "label", "out", "text"}]}
// Relative "out"/"html" paths resolve against the jobs file's directory. cap, note and label are transparent PNGs
// laid over a clip. Layouts are drawn for a frame 1080 px tall and scaled to "height"; caption and note
// coordinates are pixels of the width × height frame. Exit 1 names the first job that failed.
const path = require('path');
const fs = require('fs');
const { pathToFileURL } = require('url');

const fail = (msg, code = 2) => { console.error(`slides: ${msg}`); process.exit(code); };

// Playwright comes from a dir of the user's choice, never from the target app's tree.
function playwright() {
  const paths = [process.env.PLAYWRIGHT_DIR, process.cwd(), __dirname].filter(Boolean);
  try {
    return require(require.resolve('playwright', { paths }));
  } catch {
    return fail(`playwright not found in ${paths.join(', ')}; run npm install in ${__dirname} or set PLAYWRIGHT_DIR`);
  }
}

const esc = s => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
// A theme value goes into CSS: no character that could close the rule or the style element.
const css = (v, d) => (typeof v === 'string' && v.trim() && !/[;{}<>]/.test(v) ? v : d);

function themeOf(t = {}) {
  return {
    accent: css(t.accent, '#e8711a'), accent2: css(t.accent2, '#2b8fd6'), paper: css(t.paper, '#faf8f3'), ink: css(t.ink, '#2a2420'),
    font: css(t.font, 'system-ui, sans-serif'), features: css(t.fontFeatures, ''),
    fontCss: typeof t.fontCss === 'string' ? t.fontCss.replace(/<\/style/gi, '') : '',
  };
}

// The page frame: CSS px in a frame 1080 tall (cw × 1080), drawn at device scale k = height / 1080.
function page(T, cw, body, { transparent = false, extraCss = '', cls = '' } = {}) {
  // (color-mix, not a hex alpha suffix: the theme may give any CSS colour, e.g. "red" or "rgb(…)")
  const tint = c => `color-mix(in srgb, ${c} 15%, transparent)`;
  const bg = transparent ? 'transparent' : `radial-gradient(circle at 85% 10%,${tint(T.accent2)},transparent 45%),radial-gradient(circle at 5% 95%,${tint(T.accent)},transparent 45%),${T.paper}`;
  return `<!doctype html><html><head><meta charset="utf-8">${T.fontCss ? `<style>${T.fontCss}</style>` : ''}<style>
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:${cw}px;height:1080px;overflow:hidden}
body{font-family:${T.font};${T.features ? `font-feature-settings:${T.features};` : ''}color:${T.ink};background:${bg};position:relative}
${extraCss}</style></head><body${cls ? ` class="${cls}"` : ''}>${body}</body></html>`;
}

const SLIDE_CSS = T => `
body{display:flex;align-items:center;gap:64px;padding:90px 110px}
body:before{content:"";position:absolute;left:0;top:0;right:0;height:18px;background:linear-gradient(90deg,${T.accent},${T.accent2})}
.k{display:inline-block;font-weight:900;font-size:30px;color:#fff;background:${T.accent};padding:8px 22px;border-radius:999px;margin-bottom:26px;letter-spacing:.3px}
h1{font-size:120px;font-weight:900;line-height:1.02;letter-spacing:-1px;margin-bottom:28px}
h2{font-size:80px;font-weight:900;line-height:1.05;margin-bottom:40px;letter-spacing:-.5px}
.sub{font-size:42px;font-weight:700;opacity:.82;max-width:900px;line-height:1.25}
.col{flex:1 1 0;min-width:0}
ol{list-style:none;display:flex;flex-direction:column;gap:26px}
li{display:flex;gap:24px;align-items:flex-start;font-size:44px;font-weight:700;line-height:1.22}
li b{flex:none;width:64px;height:64px;border-radius:20px;background:${T.accent2};color:#fff;font-size:38px;font-weight:900;display:flex;align-items:center;justify-content:center}
.pic{flex:0 0 820px;border-radius:36px;overflow:hidden;box-shadow:0 24px 60px #0004,0 0 0 10px #fff;transform:rotate(-1deg)}
.title .pic{flex-basis:860px;transform:rotate(1.5deg)}
.split .pic{flex-basis:1000px;transform:none}
.pic img{display:block;width:100%;height:auto;max-height:860px;object-fit:cover}
.pic.phone{flex:0 0 auto;max-width:900px;border-radius:48px;box-shadow:0 24px 60px #0005,0 0 0 18px ${T.ink}}
.pic.phone img{width:auto;max-width:900px;max-height:860px;object-fit:contain}
.steps{flex-direction:column;align-items:stretch;justify-content:center}
.row{display:flex;gap:28px;align-items:stretch}
.step{flex:1 1 0;min-width:0;background:#fff;border-radius:28px;padding:36px 32px;box-shadow:0 14px 40px #0002;border-top:12px solid ${T.accent2};position:relative}
.step b{display:block;font-size:64px;font-weight:900;color:${T.accent};margin-bottom:12px}
.step span{display:block;font-size:38px;font-weight:700;line-height:1.22}
.end{justify-content:center;text-align:center}
.end .col{flex:0 1 1400px}
.end ol{align-items:center}
.end li{text-align:left}`;

const pic = (img, phone) => (img ? `<div class="pic${phone ? ' phone' : ''}"><img src="${esc(img)}"></div>` : '');
const points = s => (s.points || []).map((p, i) => `<li><b>${i + 1}</b><span>${esc(p)}</span></li>`).join('');
const head = (s, tag = 'h2') => `${s.kicker ? `<div class="k">${esc(s.kicker)}</div>` : ''}<${tag}>${esc(s.title)}</${tag}>${s.sub ? `<p class="sub">${esc(s.sub)}</p>` : ''}`;

// Five layouts: title, points (numbered), split (text + a large image), steps (numbered cards in a row), end.
function slideHtml(T, cw, s, img) {
  const layouts = {
    title: () => `<div class="col">${head(s, 'h1')}</div>${pic(img, s.phone)}`,
    points: () => `<div class="col">${head(s)}<ol>${points(s)}</ol></div>${pic(img, s.phone)}`,
    split: () => `<div class="col">${head(s)}${s.points?.length ? `<ol>${points(s)}</ol>` : ''}</div>${pic(img, s.phone)}`,
    steps: () => `<div>${head(s)}</div><div class="row">${(s.points || []).map((p, i) => `<div class="step"><b>${i + 1}</b><span>${esc(p)}</span></div>`).join('')}</div>`,
    end: () => `<div class="col">${head(s)}${s.points?.length ? `<ol>${points(s)}</ol>` : ''}</div>`,
  };
  if (!layouts[s.layout]) throw new Error(`unknown slide layout "${s.layout}"`);
  return page(T, cw, layouts[s.layout](), { extraCss: SLIDE_CSS(T), cls: s.layout });
}

const KIND = T => ({ ok: '#1f9d48', bad: '#d6303a', info: T.ink });

// A caption pill synced with one sentence, with an optional arrow from the pill (or "from") to a point.
function capHtml(T, cw, c, k) {
  const bg = KIND(T)[c.kind] || T.ink;
  const pos = { bottom: 'left:50%;bottom:56px;transform:translateX(-50%)', top: 'left:50%;top:150px;transform:translateX(-50%)',
    head: 'left:50%;top:34px;transform:translateX(-50%)', left: 'left:56px;bottom:56px', right: 'right:56px;bottom:56px',
    tl: 'left:40px;top:250px;font-size:42px', tr: 'right:40px;top:250px;font-size:42px' }[c.pos || 'bottom'];
  if (!pos) throw new Error(`unknown caption pos "${c.pos}"`);
  let arrow = '';
  if (c.arrow) {
    const W = cw, H = 1080, [x, y] = c.arrow.map(v => v / k);
    const dx = { top: W / 2, left: 360, right: W - 360, tl: 300, tr: W - 300 }[c.pos] ?? W / 2;
    const dy = { top: 230, tl: 300, tr: 300, head: 116 }[c.pos] ?? H - 130;
    const [sx, sy] = c.from ? c.from.map(v => v / k) : [dx, dy];
    const a = Math.atan2(y - sy, x - sx), ex = x - Math.cos(a) * 18, ey = y - Math.sin(a) * 18;
    const h = (d, s) => `${(x - Math.cos(a + s) * d).toFixed(0)},${(y - Math.sin(a + s) * d).toFixed(0)}`;
    const g = (col, w, d, s) => `<g stroke="${col}" stroke-width="${w}" stroke-linecap="round" fill="${col}"><line x1="${sx}" y1="${sy}" x2="${ex}" y2="${ey}"/><polygon points="${x},${y} ${h(d, s)} ${h(d, -s)}" stroke-linejoin="round"/></g>`;
    arrow = `<svg width="${W}" height="${H}" style="position:absolute;inset:0">${g('#fff', 22, 54, 0.45)}${g(bg, 12, 46, 0.42)}</svg>`;
  }
  return page(T, cw, `${arrow}<div class="c">${esc(c.text)}</div>`, { transparent: true,
    extraCss: `.c{position:absolute;${pos};font-weight:900;font-size:50px;line-height:1.15;color:#fff;background:${bg};padding:16px 40px;border-radius:999px;box-shadow:0 10px 30px #0007,0 0 0 5px #fff;white-space:nowrap}` });
}

// A timed callout box with an optional arrow from the nearest edge of the box to a point.
function noteHtml(T, cw, n, k) {
  const c = KIND(T)[n.tone] || T.accent;
  const [x, y] = (n.pos || [60, 60]).map(v => v / k), w = (n.w || 760) / k, arrow = n.arrow ? n.arrow.map(v => v / k) : null;
  const script = `<script>const a=${JSON.stringify(arrow)};if(a)document.fonts.ready.then(()=>{const r=document.querySelector(".n").getBoundingClientRect(),
sx=a[0]<r.left?r.left:a[0]>r.right?r.right:a[0],sy=a[1]<r.top?r.top:a[1]>r.bottom?r.bottom:a[1],dx=a[0]-sx,dy=a[1]-sy,L=Math.hypot(dx,dy)||1,ux=dx/L,uy=dy/L,h=34,
ex=a[0]-ux*h*.9,ey=a[1]-uy*h*.9,p=(k,s)=>[a[0]-ux*h+(-uy)*k*s,a[1]-uy*h+ux*k*s],l1=p(1,h*.62),l2=p(-1,h*.62);
document.querySelector("svg").innerHTML=[["#fff",22],[${JSON.stringify(c)},11]].map(([col,w])=>'<line x1="'+sx+'" y1="'+sy+'" x2="'+ex+'" y2="'+ey+'" stroke="'+col+'" stroke-width="'+w+'" stroke-linecap="round"/><polygon points="'+a+' '+l1+' '+l2+'" fill="'+col+'" stroke="'+col+'" stroke-width="'+(w-10)+'" stroke-linejoin="round"/>').join("");});</script>`;
  return page(T, cw, `<svg width="${cw}" height="1080"></svg><div class="n">${esc(n.text)}</div>${script}`, { transparent: true,
    extraCss: `svg{position:absolute;inset:0}.n{position:absolute;left:${x}px;top:${y}px;max-width:${w}px;font-weight:900;font-size:46px;line-height:1.15;color:#fff;background:${c};padding:16px 32px;border-radius:28px;border:5px solid #fff;box-shadow:0 10px 30px #0007}` });
}

// The pill over a clip that has no captions ("Live from the app").
const labelHtml = (T, cw, text) => page(T, cw, `<div class="l">${esc(text)}</div>`, { transparent: true,
  extraCss: `.l{position:absolute;left:48px;bottom:44px;font-weight:900;font-size:40px;color:#fff;background:${T.accent};padding:12px 30px;border-radius:999px;box-shadow:0 8px 26px #0006}` });

// Fonts and every image in, then one more frame, so the PNG never catches a fallback font or a half-decoded image.
const settle = pg => pg.evaluate(async () => {
  await document.fonts.ready;
  await Promise.all([...document.images].map(i => (i.complete ? null : new Promise(r => { i.onload = i.onerror = r; }))));
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  return [...document.images].filter(i => !i.naturalWidth).map(i => i.src);
});

async function main() {
  const file = process.argv[2], usage = 'usage: node slides.cjs <jobs.json>   (the jobs format is in the header of this file)';
  if (file === '--help' || file === '-h') { console.log(usage); process.exit(0); }
  if (!file || file.startsWith('-') || process.argv.length > 3) fail(`bad arguments\n${usage}`);
  let spec;
  try { spec = JSON.parse(fs.readFileSync(file, 'utf8')); } catch (e) { fail(`${file}: ${e.message}`); }
  const W = spec.width || 1920, H = spec.height || 1080;
  if (!Number.isInteger(W) || !Number.isInteger(H) || W <= 0 || H <= 0) fail('width and height must be positive integers');
  if (!Array.isArray(spec.jobs)) fail('"jobs" must be an array');
  const base = path.dirname(path.resolve(file)), T = themeOf(spec.theme), k = H / 1080, cw = Math.round(W / k);
  const t0 = Date.now();
  const { chromium } = playwright();
  const browser = await chromium.launch({ headless: true });
  const tmp = fs.mkdtempSync(path.join(require('os').tmpdir(), 'pitch-slides-'));
  let done = 0, failed = null;
  try {
    const pg = await (await browser.newContext({ viewport: { width: cw, height: 1080 }, deviceScaleFactor: k })).newPage();
    for (const [i, job] of spec.jobs.entries()) {
      const name = `job ${i} (${job.kind} → ${job.out})`;
      try {
        if (!job.out) throw new Error('no "out"');
        const out = path.resolve(base, job.out);
        fs.mkdirSync(path.dirname(out), { recursive: true });
        let html = null, url = null, transparent = true;
        if (job.kind === 'slide') { html = slideHtml(T, cw, job.slide || {}, job.img || null); transparent = false; }
        else if (job.kind === 'slide-html') { url = pathToFileURL(path.resolve(base, job.html)).href; transparent = false; }
        else if (job.kind === 'cap') html = capHtml(T, cw, typeof job.cap === 'string' ? { text: job.cap } : job.cap || {}, k);
        else if (job.kind === 'note') html = noteHtml(T, cw, job.note || {}, k);
        else if (job.kind === 'label') html = labelHtml(T, cw, job.text);
        else throw new Error(`unknown kind "${job.kind}"`);
        if (html) { const f = path.join(tmp, `job_${i}.html`); fs.writeFileSync(f, html); url = pathToFileURL(f).href; }
        await pg.goto(url, { waitUntil: 'load' });
        const broken = await settle(pg);
        if (broken.length) throw new Error(`image did not load: ${broken[0]}`);
        await pg.screenshot({ path: out, omitBackground: transparent });
        done++;
      } catch (e) {
        failed = `${name} failed: ${String(e.message || e).split('\n')[0]}`;
        break;
      }
    }
  } finally {
    await browser.close();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
  if (failed) fail(failed, 1);
  console.log(`slides: ${done} PNGs (${W}×${H}) in ${((Date.now() - t0) / 1000).toFixed(1)} s`);
}

main().catch(e => fail(e.stack || String(e), 1));
