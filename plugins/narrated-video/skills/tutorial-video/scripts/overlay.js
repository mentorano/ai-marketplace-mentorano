// Injected into every page of the recording: a visible cursor, a click ripple, a spotlight ring around
// the element being used, a smooth zoom on the zoom target and an in-page chapter caption.
// record.cjs prepends window.__demoConfig (brand colours, part label, zoom target, video size) to this file in one init script.
(() => {
  if (window.__demo) return;
  const cfg = window.__demoConfig || {};
  const brand = cfg.brand || {};
  const accent = brand.accent || '#3b6ea8', dark = brand.accent_dark || '#2a4f7a';
  const paper = brand.paper || '#f7f7f5', ink = brand.ink || '#222222';
  const label = brand.part_label || 'PART';
  const W = cfg.width || 1280, H = cfg.height || 720;
  const css = `
  #demo-cursor{position:fixed;left:0;top:0;width:34px;height:34px;z-index:2147483647;pointer-events:none;
    transform:translate(-4px,-3px);transition:none;filter:drop-shadow(0 2px 3px rgba(0,0,0,.45))}
  .demo-ripple{position:fixed;z-index:2147483646;pointer-events:none;width:20px;height:20px;border-radius:50%;
    border:4px solid ${accent};transform:translate(-50%,-50%) scale(.4);opacity:1;animation:demoRip .7s ease-out forwards}
  @keyframes demoRip{to{transform:translate(-50%,-50%) scale(3.2);opacity:0}}
  #demo-spot{position:fixed;z-index:2147483645;pointer-events:none;border:4px solid ${accent};border-radius:10px;
    box-shadow:0 0 0 9999px rgba(20,20,20,.38),0 0 18px 4px color-mix(in srgb, ${accent} 70%, transparent);opacity:0;transition:all .45s ease}
  #demo-caption{position:fixed;left:var(--demo-caption-left,50%);top:var(--demo-caption-top,236px);z-index:2147483644;pointer-events:none;
    transform:translate(-50%,-8px);opacity:0;transition:opacity .45s ease,transform .45s ease;max-width:${Math.round(W / 2)}px;
    background:${paper};border-left:8px solid ${dark};border-radius:8px;padding:12px 26px 14px;text-align:left;
    box-shadow:0 6px 24px rgba(20,20,20,.28);font-family:-apple-system,Helvetica,Arial,sans-serif}
  #demo-caption.on{opacity:1;transform:translate(-50%,0)}
  #demo-caption .n{font-weight:600;font-size:14px;letter-spacing:2px;color:${dark}}
  #demo-caption .t{font-family:Georgia,'Times New Roman',serif;font-weight:700;font-size:30px;color:${ink};line-height:1.15}
  #demo-caption .s{font-size:17px;color:${ink};opacity:.78;margin-top:4px}
  `;
  const svg = `<svg viewBox="0 0 24 24" width="34" height="34"><path d="M3 2 L3 19 L7.5 14.8 L10.6 21.6 L13.4 20.4 L10.4 13.8 L16.6 13.6 Z" fill="#fff" stroke="#111" stroke-width="1.4" stroke-linejoin="round"/></svg>`;
  // Cursor, spot and caption hang on <html>, not <body>, so they do not scale when the zoom target is <body>.
  function setup() {
    if (document.getElementById('demo-cursor')) return;
    const st = document.createElement('style'); st.textContent = css; document.documentElement.appendChild(st);
    const c = document.createElement('div'); c.id = 'demo-cursor'; c.innerHTML = svg; document.documentElement.appendChild(c);
    const s = document.createElement('div'); s.id = 'demo-spot'; document.documentElement.appendChild(s);
    const pos = window.__demoPos || { x: W / 2, y: H / 2 }; c.style.left = pos.x + 'px'; c.style.top = pos.y + 'px';
  }
  // The zoom_target of beats.json; a selector that matches nothing falls back to <body>.
  function zoomTarget() {
    let el = null;
    try { el = cfg.zoom_target ? document.querySelector(cfg.zoom_target) : null; } catch { /* invalid selector */ }
    return el || document.body;
  }
  document.addEventListener('mousemove', e => {
    setup(); const c = document.getElementById('demo-cursor');
    c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px';
    window.__demoPos = { x: e.clientX, y: e.clientY };
  }, true);
  document.addEventListener('mousedown', e => {
    const r = document.createElement('div'); r.className = 'demo-ripple';
    r.style.left = e.clientX + 'px'; r.style.top = e.clientY + 'px';
    document.documentElement.appendChild(r); setTimeout(() => r.remove(), 800);
  }, true);
  window.__demo = {
    setup,
    spot(rect, pad = 8) {
      setup(); const s = document.getElementById('demo-spot');
      if (!rect) { s.style.opacity = '0'; return; }
      s.style.left = (rect.x - pad) + 'px'; s.style.top = (rect.y - pad) + 'px';
      s.style.width = (rect.width + 2 * pad) + 'px'; s.style.height = (rect.height + 2 * pad) + 'px'; s.style.opacity = '1';
    },
    // The chapter title inside the page, for chapters that do not change the screen.
    caption(c) {
      setup(); let el = document.getElementById('demo-caption');
      if (!el) { el = document.createElement('div'); el.id = 'demo-caption'; document.documentElement.appendChild(el); }
      if (!c) { el.classList.remove('on'); return; }
      const m = c.title.match(/^(\d+)\.\s*(.*)$/);
      el.replaceChildren(...[[m ? label + ' ' + m[1] : '', 'n'], [m ? m[2] : c.title, 't'], [c.subtitle || '', 's']]
        .filter(([text]) => text).map(([text, cls]) => Object.assign(document.createElement('div'), { className: cls, textContent: text })));
      // 0 is a valid position; a missing one goes back to the default.
      for (const [v, prop] of [[c.top, '--demo-caption-top'], [c.left, '--demo-caption-left']]) {
        if (v != null) el.style.setProperty(prop, v + 'px'); else el.style.removeProperty(prop);
      }
      el.classList.add('on');
    },
    // rect is in viewport coordinates of the unzoomed page; the origin is converted to the target's own box.
    zoom(rect, scale) {
      const el = zoomTarget();
      el.style.transition = 'transform .9s ease-in-out';
      if (!rect) { el.style.transform = ''; return; }
      const box = el.getBoundingClientRect();
      const cx = rect.x + rect.width / 2 - box.left, cy = rect.y + rect.height / 2 - box.top;
      el.style.transformOrigin = `${cx}px ${cy}px`;
      el.style.transform = `scale(${scale})`;
    },
  };
  if (document.readyState !== 'loading') setup(); else document.addEventListener('DOMContentLoaded', setup);
})();
