// Renders a title card PNG per chapter (and the teaser card) from beats.json into cards/, at the video size.
// Cards are HTML screenshots because ffmpeg builds often lack drawtext; no text is ever drawn in ffmpeg.
const fs = require('fs'); const path = require('path');
const { videoDir, checkBeats, playwright, videoSize } = require('./helpers.cjs').startup;

const DIR = videoDir();
const d = checkBeats(DIR);
const { chromium } = playwright();
const { width: W, height: H } = videoSize(d);
const brand = d.brand || {};
const accent = brand.accent_dark || brand.accent || '#2a4f7a';
const paper = brand.paper || '#f7f7f5', ink = brand.ink || '#222222';
const label = brand.part_label || 'PART', footer = brand.footer || '';
const esc = s => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
// Sizes were tuned at 1280 px wide; other sizes scale with the width.
const px = n => Math.round(n * W / 1280) + 'px';
const sans = '-apple-system,Helvetica,Arial,sans-serif';

(async () => {
  fs.mkdirSync(path.join(DIR, 'cards'), { recursive: true });
  const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: W, height: H } });
  // A chapter with "card": false shows its title inside the page while it is recorded.
  const cards = d.chapters.filter(c => c.card !== false).map(c => ({ id: c.id, title: c.title, sub: c.subtitle }));
  if (d.teaser_card) cards.push({ id: 'teaser', title: d.teaser_card.title, sub: d.teaser_card.subtitle });
  for (const c of cards) {
    const m = c.title.match(/^(\d+)\.\s*(.*)$/);
    const num = m ? m[1] : ''; const title = m ? m[2] : c.title;
    await p.setContent(`<html><body style="margin:0;width:${W}px;height:${H}px;background:${paper};font-family:Georgia,'Times New Roman',serif;display:flex;align-items:center;">
      <div style="position:absolute;left:0;top:0;bottom:0;width:${px(22)};background:${accent}"></div>
      <div style="margin-left:${px(140)};max-width:${px(1000)}">
        ${num ? `<div style="font:600 ${px(30)} ${sans};color:${accent};letter-spacing:2px;margin-bottom:${px(18)}">${esc(label)} ${num}</div>` : ''}
        <div style="font-size:${px(84)};font-weight:700;color:${ink};line-height:1.1">${esc(title)}</div>
        <div style="width:${px(120)};height:${px(5)};background:${accent};margin:${px(34)} 0 ${px(30)}"></div>
        <div style="font:400 ${px(38)} ${sans};color:${ink};opacity:.78">${esc(c.sub)}</div>
      </div>
      ${footer ? `<div style="position:absolute;right:${px(60)};bottom:${px(44)};font:400 ${px(22)} ${sans};color:${ink};opacity:.55">${esc(footer)}</div>` : ''}
    </body></html>`);
    await p.screenshot({ path: path.join(DIR, 'cards', `${c.id}.png`) });
    console.log('card', c.id);
  }
  await b.close();
})().catch(e => { console.error(e.message || e); process.exit(1); });
