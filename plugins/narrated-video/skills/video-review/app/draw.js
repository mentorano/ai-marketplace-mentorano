// Drawing over the paused video: a canvas laid exactly over the video picture. Shapes are kept
// normalized to 0..1 of the picture, so they survive resizes and render at any size.

import {
  arrowHead, contentRect, denormalizeShape, isTinyShape, labelPoint, normalizeShape, rectFromPoints,
} from "./lib.js";

const COLOR = "#ff3b30";

/** Paints normalized shapes on a 2D context of w×h pixels. */
export function paintShapes(ctx, shapes, w, h) {
  const lw = Math.max(2, w / 400);
  ctx.save();
  ctx.lineWidth = lw;
  ctx.strokeStyle = COLOR;
  ctx.fillStyle = COLOR;
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  for (const norm of shapes) {
    const s = denormalizeShape(norm, w, h);
    ctx.beginPath();
    if (s.type === "rect") {
      ctx.strokeRect(s.x, s.y, s.w, s.h);
    } else if (s.type === "arrow") {
      ctx.moveTo(s.x1, s.y1);
      ctx.lineTo(s.x2, s.y2);
      const [p, q] = arrowHead(s.x1, s.y1, s.x2, s.y2, lw * 6);
      ctx.moveTo(p[0], p[1]);
      ctx.lineTo(s.x2, s.y2);
      ctx.lineTo(q[0], q[1]);
      ctx.stroke();
    } else if (s.type === "path" && s.points.length) {
      ctx.moveTo(s.points[0][0], s.points[0][1]);
      for (const [x, y] of s.points.slice(1)) ctx.lineTo(x, y);
      ctx.stroke();
    }
    if (s.label) paintLabel(ctx, s, lw);
  }
  ctx.restore();
}

function paintLabel(ctx, s, lw) {
  const p = labelPoint(s);
  const size = Math.round(lw * 7);
  ctx.font = `600 ${size}px system-ui, sans-serif`;
  const pad = lw * 1.5;
  const tw = ctx.measureText(s.label).width;
  const y = Math.max(p.y - size - pad * 2, 0);
  ctx.fillStyle = COLOR;
  ctx.fillRect(p.x, y, tw + pad * 2, size + pad * 2);
  ctx.fillStyle = "#fff";
  ctx.textBaseline = "top";
  ctx.fillText(s.label, p.x + pad, y + pad);
}

/** The current video frame with the shapes burned in, at the video's native size, as PNG. */
export function renderFramePng(video, shapes) {
  const w = video.videoWidth;
  const h = video.videoHeight;
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d");
  ctx.drawImage(video, 0, 0, w, h);
  paintShapes(ctx, shapes, w, h);
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("cannot encode the frame as PNG"))), "image/png");
  });
}

export class Overlay {
  constructor(canvas, video) {
    this.canvas = canvas;
    this.video = video;
    this.ctx = canvas.getContext("2d");
    this.shapes = [];       // normalized, the drawing being made or shown
    this.drawing = false;   // accepts pointer input
    this.tool = "rect";
    this.labelSource = () => "";
    this.pending = null;    // pixel shape while the pointer is down
    canvas.addEventListener("pointerdown", (e) => this.down(e));
    canvas.addEventListener("pointermove", (e) => this.move(e));
    canvas.addEventListener("pointerup", (e) => this.up(e));
    canvas.addEventListener("pointercancel", () => { this.pending = null; this.render(); });
    new ResizeObserver(() => this.fit()).observe(video);
  }

  /** Lays the canvas over the picture inside the video element (object-fit: contain). */
  fit() {
    const v = this.video;
    const r = contentRect(v.clientWidth, v.clientHeight, v.videoWidth, v.videoHeight);
    const dpr = window.devicePixelRatio || 1;
    Object.assign(this.canvas.style, {
      left: `${v.offsetLeft + r.x}px`, top: `${v.offsetTop + r.y}px`,
      width: `${r.w}px`, height: `${r.h}px`,
    });
    this.canvas.width = Math.max(1, Math.round(r.w * dpr));
    this.canvas.height = Math.max(1, Math.round(r.h * dpr));
    this.render();
  }

  start(shapes = []) {
    this.shapes = shapes.map((s) => ({ ...s }));
    this.drawing = true;
    this.canvas.classList.add("drawing");
    this.canvas.hidden = false;
    this.fit();
  }

  show(shapes) {
    this.drawing = false;
    this.canvas.classList.remove("drawing");
    this.shapes = shapes.map((s) => ({ ...s }));
    this.canvas.hidden = !this.shapes.length;
    this.fit();
  }

  clear() {
    this.drawing = false;
    this.pending = null;
    this.shapes = [];
    this.canvas.classList.remove("drawing");
    this.canvas.hidden = true;
  }

  undo() {
    this.shapes.pop();
    this.render();
  }

  point(e) {
    const r = this.canvas.getBoundingClientRect();
    const dpr = this.canvas.width / Math.max(r.width, 1);
    return { x: (e.clientX - r.left) * dpr, y: (e.clientY - r.top) * dpr };
  }

  down(e) {
    if (!this.drawing) return;
    e.preventDefault();
    this.canvas.setPointerCapture(e.pointerId);
    const p = this.point(e);
    this.origin = p;
    if (this.tool === "rect") this.pending = rectFromPoints(p, p);
    else if (this.tool === "arrow") this.pending = { type: "arrow", x1: p.x, y1: p.y, x2: p.x, y2: p.y };
    else this.pending = { type: "path", points: [[p.x, p.y]] };
  }

  move(e) {
    if (!this.pending) return;
    const p = this.point(e);
    if (this.pending.type === "rect") this.pending = rectFromPoints(this.origin, p);
    else if (this.pending.type === "arrow") Object.assign(this.pending, { x2: p.x, y2: p.y });
    else this.pending.points.push([p.x, p.y]);
    this.render();
  }

  up() {
    const s = this.pending;
    this.pending = null;
    if (!s) return;
    if (!isTinyShape(s, 4 * (window.devicePixelRatio || 1))) {
      const label = this.labelSource().trim();
      if (label) s.label = label;
      this.shapes.push(normalizeShape(s, this.canvas.width, this.canvas.height));
    }
    this.render();
  }

  render() {
    const { width: w, height: h } = this.canvas;
    this.ctx.clearRect(0, 0, w, h);
    const all = this.pending ? [...this.shapes, normalizeShape(this.pending, w, h)] : this.shapes;
    paintShapes(this.ctx, all, w, h);
  }
}
