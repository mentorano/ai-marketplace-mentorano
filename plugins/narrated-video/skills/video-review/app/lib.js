// Pure logic of the video-review page: no DOM access, so Node tests it (lib.test.mjs).
// Paths in the review file are relative to the review folder; paths in a manifest are relative
// to the manifest's folder. The server serves the review folder under /media/.

export const DEFAULT_FPS = 30;
export const DRIFT_LIMIT = 0.15;
export const SPEEDS = [0.5, 1, 1.5, 2];
export const STATUSES = ["open", "addressed", "closed", "wontfix"];

// ---------- time ----------

/** Seconds of one frame: manifest fps, else session.media fps, else 1/30 s. */
export function frameStep(manifest, media) {
  for (const fps of [manifest && manifest.fps, media && media.fps]) {
    const n = Number(fps);
    if (Number.isFinite(n) && n > 0) return 1 / n;
  }
  return 1 / DEFAULT_FPS;
}

/** Clamps a time to [0, duration] (duration unknown → only the lower bound). */
export function clampTime(t, duration) {
  let v = Number.isFinite(t) ? t : 0;
  if (v < 0) v = 0;
  if (Number.isFinite(duration) && duration > 0 && v > duration) v = duration;
  return v;
}

/** 83.456 → "1:23.456"; hours shown only when needed. */
export function formatTime(t) {
  const v = Math.max(0, Number.isFinite(t) ? t : 0);
  const ms = Math.round(v * 1000);
  const h = Math.floor(ms / 3600000);
  const m = Math.floor((ms % 3600000) / 60000);
  const s = Math.floor((ms % 60000) / 1000);
  const frac = String(ms % 1000).padStart(3, "0");
  const ss = String(s).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${ss}.${frac}` : `${m}:${ss}.${frac}`;
}

/** Rounds to 3 decimals, the precision of every time in the files. */
export function round3(t) {
  return Math.round(t * 1000) / 1000;
}

// ---------- paths ----------

export function dirname(p) {
  const i = String(p || "").lastIndexOf("/");
  return i < 0 ? "" : p.slice(0, i);
}

/** Joins a relative path onto a folder and folds "." and ".." segments. */
export function joinPath(base, rel) {
  const parts = [];
  for (const seg of `${base || ""}/${rel || ""}`.split("/")) {
    if (seg === "" || seg === ".") continue;
    if (seg === "..") {
      if (parts.length && parts[parts.length - 1] !== "..") parts.pop();
      else parts.push("..");
    } else parts.push(seg);
  }
  return parts.join("/");
}

/** URL of a file under the review folder. */
export function mediaUrl(relPath) {
  return "/media/" + String(relPath).split("/").map(encodeURIComponent).join("/");
}

/** The version entry `n` of a review, or null. */
export function findVersion(review, n) {
  return ((review && review.versions) || []).find((v) => v.n === n) || null;
}

/** The video of version `n`, relative to the review folder. External subject → its video. */
export function versionVideo(review, n, manifest) {
  const v = findVersion(review, n);
  if (v && v.video) return v.video;
  const subject = (review && review.subject) || {};
  if (subject.type === "external") return subject.video || null;
  if (manifest && manifest.video) return joinPath(dirname(subject.manifest || ""), manifest.video);
  return null;
}

/** Folder of version `n`'s manifest, relative to the review folder (stems resolve from it). */
export function manifestDir(review, n) {
  const v = findVersion(review, n);
  if (v && v.manifest) return dirname(v.manifest);
  const subject = (review && review.subject) || {};
  return dirname(subject.manifest || "");
}

const STEM_NAMES = { narration: "Voice", source: "App sound", music: "Music" };

/** `[{track, label, path}]` for a manifest's stems, paths relative to the review folder. */
export function stemSources(manifest, baseDir) {
  if (!manifest || !Array.isArray(manifest.stems) || !manifest.stems.length) return [];
  const tracks = new Map((manifest.tracks || []).map((t) => [t.id, t]));
  return manifest.stems.map((s) => {
    const track = tracks.get(s.track);
    const kind = track ? track.kind : s.track;
    const label = STEM_NAMES[kind] || (track && track.label) || s.track;
    return { track: s.track, label, path: joinPath(baseDir, s.path) };
  });
}

/** True while every stem toggle is on: play the video's own audio. */
export function allStemsOn(toggles) {
  return Object.values(toggles || {}).every(Boolean);
}

/**
 * Whether the stems play instead of the video's audio: any toggle off, or always for a player whose video's own
 * sound may not play (a segment piece.mov carries a PCM mix some browsers do not decode). No stems → never.
 */
export function usesStems(toggles, always = false) {
  const t = toggles || {};
  return Object.keys(t).length > 0 && (always || !allStemsOn(t));
}

/**
 * Where a player's sound goes. The stems play instead of the video's audio as usesStems says; while the video
 * plays on another screen (⧉ Detach video, `screen`) that window plays the sound, so this page stays silent:
 * the video muted and no stems, else the laptop would play them next to the screen's sound.
 */
export function audioRoute(toggles, { always = false, screen = false } = {}) {
  const stems = usesStems(toggles, always);
  return { videoMuted: stems || screen, stemsPlay: stems && !screen };
}

export function needsResync(videoTime, audioTime, limit = DRIFT_LIMIT) {
  return Math.abs(videoTime - audioTime) > limit;
}

/** The ffmpeg line that makes a browser-playable MP4 copy of `video`. */
export function ffmpegCommand(video) {
  const name = String(video || "video");
  const base = name.split("/").pop();
  const dot = base.lastIndexOf(".");
  const stem = dot > 0 ? base.slice(0, dot) : base;
  const out = (dot > 0 && base.slice(dot).toLowerCase() === ".mp4") ? `${stem}-h264.mp4` : `${stem}.mp4`;
  const q = (s) => `"${s.replace(/(["\\$`])/g, "\\$1")}"`;
  return `ffmpeg -i ${q(base)} -c:v libx264 -pix_fmt yuv420p -c:a aac -movflags +faststart ${q(out)}`;
}

// ---------- lanes ----------

/** The narrowest window the lanes zoom in to, in seconds. */
export const MIN_VIEW_SECS = 5;

/** `viewSecs` (the seconds the lanes show at once) kept within [MIN_VIEW_SECS, duration]. */
export function clampView(viewSecs, duration) {
  if (!(duration > 0)) return viewSecs;
  const v = Number.isFinite(viewSecs) && viewSecs > 0 ? viewSecs : duration;
  return Math.min(Math.max(v, Math.min(MIN_VIEW_SECS, duration)), duration);
}

/** How many times wider than the panel the lanes are when `viewSecs` seconds fit in it (1 = the whole video). */
export function zoomFactor(viewSecs, duration) {
  return duration > 0 ? duration / clampView(viewSecs, duration) : 1;
}

/** The zoom step of one button press, key press or mouse wheel notch. */
export const ZOOM_STEP = 1.6;

/** Pixels of wheel scroll that make one ZOOM_STEP: about one mouse notch (Chrome sends 100 px, Firefox 3 lines). */
const WHEEL_PX_PER_STEP = 100;
const WHEEL_LINE_PX = 100 / 3;  // deltaMode 1 (lines): three lines = one notch
const WHEEL_PAGE_PX = 800;      // deltaMode 2 (pages)

/**
 * The zoom factor (> 1 zooms in) of one Ctrl+wheel event, in proportion to its deltaY: a mouse notch gives
 * about one ZOOM_STEP, a trackpad pinch (many small events) zooms smoothly. One event moves at most one step.
 */
export function wheelZoomFactor(deltaY, deltaMode = 0, step = ZOOM_STEP) {
  const px = deltaMode === 1 ? deltaY * WHEEL_LINE_PX : deltaMode === 2 ? deltaY * WHEEL_PAGE_PX : deltaY;
  if (!Number.isFinite(px) || px === 0) return 1;
  const steps = Math.min(Math.max(-px / WHEEL_PX_PER_STEP, -1), 1);
  return Math.pow(step, steps);
}

/**
 * What to remember of an explicit zoom to `viewSecs` on a `duration`-second clip: the seconds when they fit in it,
 * else Infinity ("the whole video"), never the clip's own length, so a short clip does not shrink the next video.
 */
export function viewToStore(viewSecs, duration) {
  if (!(duration > 0)) return Infinity;
  const v = clampView(viewSecs, duration);  // clamp first: on a clip <= MIN_VIEW_SECS every zoom is the whole clip
  return v < duration ? v : Infinity;
}

/**
 * Whether the lanes scroll to keep the playhead in view: while the video plays, or when the playhead moved
 * since the last check (a seek while paused). A re-render while paused keeps the user's scroll.
 */
export function followsPlayhead(playing, t, lastT) {
  return playing || t !== lastT;
}

/** Lane rows for a manifest: items placed in % of the duration, overlapping items stacked. */
export function laneLayout(manifest, duration) {
  const dur = duration > 0 ? duration : (manifest && manifest.duration) || 0;
  if (!manifest || !dur) return [];
  return (manifest.tracks || []).filter((t) => (t.items || []).length).map((track) => {
    const ends = [];
    const items = [...track.items].sort((x, y) => x.a - y.a || x.b - y.b).map((item) => {
      let row = ends.findIndex((end) => end <= item.a + 1e-6);
      if (row < 0) { row = ends.length; ends.push(item.b); } else ends[row] = item.b;
      const a = clampTime(item.a, dur);
      const b = clampTime(item.b, dur);
      return { item, row, left: (a / dur) * 100, width: Math.max(((b - a) / dur) * 100, 0.15) };
    });
    return { track, rows: Math.max(ends.length, 1), items,
             estimated: track.timing === "estimated" };
  });
}

/** The item of `items` playing at time `t` (latest start wins), or null. */
export function itemAt(items, t) {
  let best = null;
  for (const it of items || []) {
    if (it.a <= t && t < it.b && (!best || it.a >= best.a)) best = it;
  }
  return best;
}

/** `{trackId: itemId}` for every track with an item under the playhead. */
export function activeItems(manifest, t) {
  const out = {};
  for (const track of (manifest && manifest.tracks) || []) {
    const it = itemAt(track.items, t);
    if (it) out[track.id] = it.id;
  }
  return out;
}

/** Narration line under the playhead and the one after it. */
export function narrationAt(manifest, t) {
  const tracks = ((manifest && manifest.tracks) || []).filter((tr) => tr.kind === "narration");
  const items = tracks.flatMap((tr) => tr.items || []).sort((x, y) => x.a - y.a);
  const current = itemAt(items, t);
  const next = current
    ? items[items.indexOf(current) + 1] || null
    : items.find((it) => it.a >= t) || null;
  return { current, next };
}

/** `{track, item}` for an item id, or null. */
export function findItem(manifest, id) {
  if (!manifest || !id) return null;
  for (const track of manifest.tracks || []) {
    const item = (track.items || []).find((it) => it.id === id);
    if (item) return { track, item };
  }
  return null;
}

/**
 * The page label of an item id: a numbered segment id ("c03", "c03.v1", "seg-0.s2") shows with
 * "p" (part) in place of its prefix, so it does not read like a comment id; other ids unchanged.
 * Display only: the manifest, the review file and the API keep the real id.
 */
export function itemLabel(id) {
  return String(id ?? "").replace(/^(?:c|seg-)(?=\d)/, "p");
}

/**
 * An item's text for display: when it starts with the item's own id ("c03 · pic …") that id shows as
 * itemLabel; an id that is only the start of a longer token ("c03b") or no leading id leaves it unchanged.
 */
export function itemText(id, text) {
  const t = String(text ?? "");
  const key = String(id ?? "");
  if (!key || !t.startsWith(key)) return t;
  const rest = t.slice(key.length);
  return /^[\p{L}\p{N}_]/u.test(rest) ? t : itemLabel(key) + rest;
}

/** The page name of a track: the chapter track is "Parts" (the page calls segments parts); others label, then id. */
export function trackLabel(track) {
  if (!track) return "";
  return track.kind === "chapter" ? "Parts" : track.label || track.id || "";
}

/** The text spoken differs from the text shown. */
export function sayDiffers(item) {
  return Boolean(item && item.say && item.say.trim() !== String(item.text || "").trim());
}

// ---------- comments ----------

/** The page label of a comment id: shown as stored ("c15"). Display only, like itemLabel. */
export function commentLabel(id) {
  return String(id ?? "");
}

/** Start time of a comment's anchor. */
export function anchorTime(anchor) {
  if (!anchor) return 0;
  if (Number.isFinite(anchor.t)) return anchor.t;
  if (Number.isFinite(anchor.a)) return anchor.a;
  return 0;
}

/**
 * The anchor sent with a new comment. kind "point" → {t}; "range" → {a, b} (swapped when
 * reversed; equal ends → a point there); "item" → the item's range plus track/item (an item without a range,
 * as an edited segment-mode comment has, → {t, track, item}).
 */
export function buildAnchor({ kind, t, a, b, track, item }) {
  if (kind === "item" && item) {
    // a point on an item (a comment made in segment mode) keeps its time t
    if (!(Number.isFinite(item.a) && Number.isFinite(item.b)) && Number.isFinite(t)) {
      return { t: round3(t), track, item: item.id };
    }
    return { a: round3(item.a), b: round3(item.b), track, item: item.id };
  }
  if (kind === "range" && Number.isFinite(a) && Number.isFinite(b)) {
    if (Math.abs(b - a) < 0.001) return { t: round3(a) };
    return { a: round3(Math.min(a, b)), b: round3(Math.max(a, b)) };
  }
  return { t: round3(Number.isFinite(t) ? t : 0) };
}

/** One-line label of an anchor: "1:02.000", "1:02.000 – 1:05.500". */
export function anchorLabel(anchor) {
  if (!anchor) return "";
  if (Number.isFinite(anchor.a) && Number.isFinite(anchor.b)) {
    return `${formatTime(anchor.a)} – ${formatTime(anchor.b)}`;
  }
  return formatTime(anchorTime(anchor));
}

/** Comments sorted by anchor time, then by number in the id. */
export function sortComments(comments) {
  const num = (c) => parseInt(String(c.id).replace(/\D/g, ""), 10) || 0;
  return [...(comments || [])].sort((x, y) => anchorTime(x.anchor) - anchorTime(y.anchor) || num(x) - num(y));
}

/** A closed comment needs nothing more: closed or won't fix. */
export function isClosed(comment) {
  return comment.status === "closed" || comment.status === "wontfix";
}

/** A stale comment was made on a version older than the one shown. */
export function isStale(comment, shownVersion) {
  return Number.isFinite(shownVersion) && comment.version < shownVersion;
}

/**
 * filter = {status: "all"|status, version: "all"|n, showClosed, hideStale}. With status "all" the
 * closed comments are left out unless showClosed; a status picked by name always shows. hideStale
 * leaves out the comments made on a version older than `shownVersion`.
 */
export function filterComments(comments, filter, shownVersion) {
  const f = filter || {};
  const statusOk = (c) => (!f.status || f.status === "all" ? f.showClosed || !isClosed(c) : c.status === f.status);
  return (comments || []).filter((c) =>
    statusOk(c) &&
    (f.version === undefined || f.version === "all" || c.version === Number(f.version)) &&
    !(f.hideStale && isStale(c, shownVersion)));
}

/** A note is required for these statuses. */
export function needsNote(status) {
  return status === "addressed" || status === "wontfix";
}

/** The owner's status actions for a comment in `status`: [{status, label}]. */
export function statusActions(status) {
  const close = { status: "closed", label: "Close" };
  const reopen = { status: "open", label: "Reopen" };
  const wontfix = { status: "wontfix", label: "Won't fix" };
  switch (status) {
    case "open": return [close, wontfix];
    case "addressed": return [close, reopen, wontfix];
    case "closed": return [reopen];
    case "wontfix": return [reopen];
    default: return [reopen];
  }
}

/**
 * How a comment relates to the version shown. Same version → {other: false}. Other version →
 * {other: true, version, sameId}, where sameId = {track, item} when the comment's item id exists
 * in the shown manifest (positional ids: the same id may be another element, so the page shows
 * both texts and claims nothing), else null.
 */
export function crossVersion(comment, shownVersion, shownManifest) {
  if (!comment || comment.version === shownVersion) return { other: false };
  const id = comment.anchor && comment.anchor.item;
  return { other: true, version: comment.version, sameId: id ? findItem(shownManifest, id) : null };
}

/** Item ids of the shown version that carry comments: Map id → count. */
export function commentedItems(comments, version) {
  const out = new Map();
  for (const c of comments || []) {
    const id = c.anchor && c.anchor.item;
    if (id && c.version === version) out.set(id, (out.get(id) || 0) + 1);
  }
  return out;
}

// ---------- drawing ----------

/** Where a video of vw×vh is drawn inside a box of bw×bh with object-fit: contain. */
export function contentRect(bw, bh, vw, vh) {
  if (!(bw > 0 && bh > 0 && vw > 0 && vh > 0)) return { x: 0, y: 0, w: bw || 0, h: bh || 0 };
  const scale = Math.min(bw / vw, bh / vh);
  const w = vw * scale;
  const h = vh * scale;
  return { x: (bw - w) / 2, y: (bh - h) / 2, w, h };
}

const clamp01 = (v) => Math.min(1, Math.max(0, v));
const r4 = (v) => Math.round(v * 10000) / 10000;

/** A rect from two corner points, any drag direction: positive w/h. */
export function rectFromPoints(p1, p2) {
  return { type: "rect", x: Math.min(p1.x, p2.x), y: Math.min(p1.y, p2.y),
           w: Math.abs(p2.x - p1.x), h: Math.abs(p2.y - p1.y) };
}

function mapShape(shape, fx, fy, fix) {
  const out = { type: shape.type };
  if (shape.type === "rect") {
    out.x = fix(shape.x * fx); out.y = fix(shape.y * fy);
    out.w = fix(shape.w * fx); out.h = fix(shape.h * fy);
  } else if (shape.type === "arrow") {
    out.x1 = fix(shape.x1 * fx); out.y1 = fix(shape.y1 * fy);
    out.x2 = fix(shape.x2 * fx); out.y2 = fix(shape.y2 * fy);
  } else if (shape.type === "path") {
    out.points = (shape.points || []).map(([x, y]) => [fix(x * fx), fix(y * fy)]);
  }
  if (shape.label) out.label = String(shape.label);
  return out;
}

/** Pixel shape on a w×h surface → shape in 0..1 coordinates (clamped, 4 decimals). */
export function normalizeShape(shape, w, h) {
  const n = mapShape(shape, 1 / w, 1 / h, (v) => r4(clamp01(v)));
  if (n.type === "rect") {
    n.w = r4(Math.min(n.w, 1 - n.x));
    n.h = r4(Math.min(n.h, 1 - n.y));
  }
  return n;
}

/** Shape in 0..1 coordinates → pixels on a w×h surface. */
export function denormalizeShape(shape, w, h) {
  return mapShape(shape, w, h, (v) => v);
}

/** A shape too small to mean anything (a click without a drag). */
export function isTinyShape(shape, minPx = 4) {
  if (shape.type === "rect") return shape.w < minPx && shape.h < minPx;
  if (shape.type === "arrow") return Math.hypot(shape.x2 - shape.x1, shape.y2 - shape.y1) < minPx;
  if (shape.type === "path") return (shape.points || []).length < 2;
  return true;
}

/** The two barb end points of an arrow head at (x2, y2). */
export function arrowHead(x1, y1, x2, y2, size) {
  const ang = Math.atan2(y2 - y1, x2 - x1);
  const spread = Math.PI / 7;
  return [
    [x2 - size * Math.cos(ang - spread), y2 - size * Math.sin(ang - spread)],
    [x2 - size * Math.cos(ang + spread), y2 - size * Math.sin(ang + spread)],
  ];
}

/** Point where a shape's label is drawn. */
export function labelPoint(shape) {
  if (shape.type === "rect") return { x: shape.x, y: shape.y };
  if (shape.type === "arrow") return { x: shape.x1, y: shape.y1 };
  const p = (shape.points || [])[0] || [0, 0];
  return { x: p[0], y: p[1] };
}

// ---------- segment mode ----------
//
// A manifest written by `build.py assemble` gives each item of the chapter track a `piece`: the segment rendered
// alone, its two stems and its takes. The page's segment mode ("Parts") plays one piece at a time, plays its takes
// A/B (listen only), accepts it, and comments on it. Server fields come from GET /api/segments; every read of that
// response goes through segmentRows, so a change of the response shape is fixed here.

/** The chapter track of a manifest, or null. */
export function chapterTrack(manifest) {
  return ((manifest && manifest.tracks) || []).find((t) => t.kind === "chapter") || null;
}

/** True when the manifest's chapter track has an item with a `piece` (an `assemble` build): segment mode is offered. */
export function hasPieces(manifest) {
  const track = chapterTrack(manifest);
  return Boolean(track && (track.items || []).some((it) => it && typeof it.piece === "object" && it.piece));
}

/** A take file name as /takes/ serves it: `<16 hex key>.wav` or `<key>.prev[.N].wav`. */
export const TAKE_NAME = /^([0-9a-f]{16})(\.prev(?:\.([0-9]+))?)?\.wav$/;

/** The page name of a take file: "current", "previous", "previous 2"; another key's file adds "earlier take <key>". */
export function takeLabel(name, currentKey) {
  const m = TAKE_NAME.exec(String(name || ""));
  if (!m) return String(name || "");
  const which = m[2] ? (m[3] ? `previous ${m[3]}` : "previous") : "current";
  if (!currentKey || m[1] === currentKey) return which;
  return `earlier take ${m[1].slice(0, 8)}… ${which === "current" ? "" : `(${which})`}`.trim();
}

/** URL of a take file of version `n`, or null for a name the /takes/ route would refuse. */
export function takeUrl(n, name) {
  if (!Number.isInteger(n) || !TAKE_NAME.test(String(name || ""))) return null;
  return `/takes/${n}/${name}`;
}

/** One line of take facts from a `tts/index.jsonl` line: text, voice, seed, seconds, the parts present. */
export function takeInfo(line) {
  if (!line || typeof line !== "object") return "";
  const parts = [];
  if (line.text) parts.push(`“${line.text}”`);
  if (line.voice) parts.push(`voice ${line.voice}`);
  if (line.seed !== undefined && line.seed !== null) parts.push(`seed ${line.seed}`);
  if (Number.isFinite(line.secs)) parts.push(`${line.secs.toFixed(2)} s`);
  return parts.join(" · ");
}

/**
 * The slice of a shared oneTake take that is this line's sentence: {a, b, secs} in take seconds, or null (a
 * take of its own, or the server found no split of the take now on disk). The page plays A only between a and b.
 */
export function takeSlice(take) {
  const s = take && take.slice;
  if (!s || !Number.isFinite(s.a) || !Number.isFinite(s.b) || s.a < 0 || s.b <= s.a) return null;
  return { a: s.a, b: s.b, secs: round3(s.b - s.a) };
}

/** The A source of a take: the URL with a media fragment `#t=a,b` for a slice (the start in Chrome and Safari). */
export function sliceUrl(url, slice) {
  if (!url || !slice) return url;
  return `${url}#t=${slice.a.toFixed(3)},${slice.b.toFixed(3)}`;
}

/**
 * takeInfo of a sliced A: the slice's seconds in place of the whole take's and where it sits; no text, since the
 * index line's text is the whole segment's and the panel already shows the sentence.
 */
export function sliceInfo(line, slice) {
  if (!slice) return takeInfo(line);
  const facts = takeInfo({ ...(line && typeof line === "object" ? line : {}), text: "", secs: slice.secs });
  return `${facts} · ${slice.a.toFixed(2)}–${slice.b.toFixed(2)} s of the segment's one take`;
}

function fileEntry(f, index) {
  if (!f) return null;
  const o = typeof f === "string" ? { name: f } : f;
  const name = o.name || o.file || String(o.path || "").split("/").pop();
  const m = TAKE_NAME.exec(name || "");
  if (!m) return null;
  const key = o.key || m[1];
  return { name, key, size: o.size ?? null, mtime: o.mtime ?? null,
           index: o.index || (index && index[key]) || null };
}

/** The takes of one listed segment: [{item, key, a, b: [file], index, slice}], file = {name, key, size, mtime, index}. */
function takeRows(api, piece) {
  const index = (api && api.index) || {};
  const listed = Array.isArray(api && api.takes) ? api.takes : [];
  const byItem = new Map(listed.map((t) => [t.item, t]));
  const names = (piece && Array.isArray(piece.takes)) ? piece.takes : listed;
  return names.map((pt) => {
    const t = byItem.get(pt.item) || listed.find((x) => x.key && x.key === pt.key) || pt;  // by item, else by key
    const key = t.key || pt.key;
    const a = fileEntry(t.a ?? t.A ?? t.current ?? null, index);
    const b = [].concat(t.b ?? t.B ?? t.candidates ?? t.prev ?? []).map((f) => fileEntry(f, index)).filter(Boolean);
    return { item: pt.item, key, a, b, index: t.index || (a && a.index) || index[key] || null, slice: t.slice || null };
  });
}

/** Why a segment cannot be played, or "" when it can: only the server's playable=true allows it. */
export function unplayableReason(row) {
  // the server's `disk` is the segment's piece.json: a piece is built, but this version was joined without it
  if (row.standIn && row.disk) return "a stand-in: this version has a slate in place of the piece built for this segment; assemble again without --stand-in to review it";
  if (row.standIn && row.live === null) return "a stand-in: this version has a slate in place of a piece";
  if (row.standIn) return "a stand-in: no piece was built for this segment (a slate fills its time)";
  if (row.playable === false) return "the piece's generation folder is gone (cleaned or the version is old): rebuild to review it";
  if (row.playable !== true) return "the segment listing (GET /api/segments) is not loaded";
  return "";
}

/**
 * The segment list: one row per chapter item with a `piece`, in film order, joined with the GET /api/segments
 * listing by id (`listing` = {segments: [...]} or the array; null while it is not loaded: server facts unknown).
 * Row: {id, label, text, a, b, secs, piece, standIn, live, playable, disk, accepted, acceptedSame, since, music,
 * takes}.
 */
export function segmentRows(manifest, listing) {
  const track = chapterTrack(manifest);
  if (!track) return [];
  const list = Array.isArray(listing) ? listing : (listing && listing.segments) || [];
  const byId = new Map(list.map((s) => [s.id, s]));
  return [...(track.items || [])].filter((it) => it && it.piece && typeof it.piece === "object")
    .sort((x, y) => x.a - y.a)
    .map((it) => {
      const api = byId.get(it.id) || null;
      const piece = it.piece;
      const standIn = piece.standIn === true;
      return {
        id: it.id, label: itemLabel(it.id), text: it.text || "", a: it.a, b: it.b, secs: round3(it.b - it.a),
        track: track.id, item: it, piece, standIn,
        live: api ? api.live === true : null,
        playable: standIn ? false : api ? api.playable !== false : null,
        disk: api ? api.disk || null : null,
        accepted: api ? api.accepted || null : null,
        acceptedSame: api ? api.acceptedSame === true : null,
        since: api ? api.since || null : null,
        music: standIn || !api ? null : api.music || null,
        takes: standIn ? [] : takeRows(api, piece),
      };
    });
}

/** The statuses of `review.py diff` that mean a segment differs from the previous version. */
const SINCE_CHANGED = new Set(["changed", "stand-in → piece", "piece → stand-in"]);

/**
 * The "changed since vN" / "new since vN" badge of a row from the listing's `since` ({version, status, stages},
 * the comparison of `review.py diff`), with a title naming what changed the way the diff does; null when the
 * segment is the same as in the previous version, or there is none to compare with.
 */
export function sinceBadge(since) {
  if (!since || !Number.isInteger(since.version)) return null;
  const v = `v${since.version}`;
  if (since.status === "added") return { kind: "since", label: `new since ${v}`, title: `not in ${v}` };
  if (!SINCE_CHANGED.has(since.status)) return null;
  const what = since.status === "changed" ? `changed: ${(since.stages || []).join(", ")}` : since.status;
  return { kind: "since", label: `changed since ${v}`, title: `${v} → this version: ${what}` };
}

/** Badges of a segment row: [{kind, label, title?}]. Server facts not loaded yet → only what the manifest says. */
export function segmentBadges(row) {
  const out = [];
  if (row.standIn) out.push({ kind: "standin", label: "stand-in" });
  else if (row.playable === false) out.push({ kind: "gone", label: "not playable" });
  if (row.live === false && !row.standIn) out.push({ kind: "newer", label: "newer piece on disk" });
  if (row.accepted) {
    out.push(row.acceptedSame
      ? { kind: "accepted", label: `accepted v${row.accepted.version}` }
      : { kind: "changed", label: `accepted v${row.accepted.version}, changed` });
  }
  const since = sinceBadge(row.since);
  if (since) out.push(since);
  return out;
}

/** Accept is offered for a built, playable piece that is still the one on disk (the server checks again: 409). */
export function canAccept(row) {
  return Boolean(row && !row.standIn && row.playable === true && row.live === true);
}

/** Undo is offered for an accepted segment, off like Accept for a stand-in and a piece that is not live. */
export function canUnaccept(row) {
  return Boolean(row && row.accepted && !row.standIn && row.live === true);
}

/** The piece's video and stems, paths relative to the review folder (`baseDir` = the manifest's folder there). */
export function pieceMedia(row, baseDir) {
  if (!row || row.standIn || !row.piece.path) return { video: null, stems: [] };
  const stems = Object.entries(row.piece.stems || {}).map(([track, path]) =>
    ({ track, label: STEM_NAMES[track] || track, path: joinPath(baseDir, path) }));
  return { video: joinPath(baseDir, row.piece.path), stems };
}

/** Piece time → film time: the segment starts at film time `a`; clamped to the segment, 3 decimals. */
export function pieceToFilm(row, t) {
  const v = Number.isFinite(t) ? t : 0;
  return round3(Math.min(Math.max(row.a + v, row.a), row.b));
}

/** The anchor of a comment made in segment mode: a point on the segment item at film time a + t. */
export function pieceAnchor(row, t) {
  return { t: pieceToFilm(row, t), track: row.track, item: row.id };
}

// ---------- the parts on disk ----------
//
// `<video stem>.parts.json` next to the review video (the video's producer writes it) lists
// the CURRENT piece of every segment in the script's order, with no film assembled: {format "narrated-video-parts",
// version 1, made, total, segments: [{id, a, b, text, kind, piece}]}, `a`/`b` in parts time (the pieces back to
// back) and piece paths relative to the parts file's folder. Segment mode's "Disk" source plays them one after another.

/** The parts file of a review video ("dir/name.mp4" → "dir/name.parts.json"), or null. */
export function partsPath(video) {
  if (!video) return null;
  const s = String(video);
  const dot = s.lastIndexOf(".");
  return (dot > s.lastIndexOf("/") ? s.slice(0, dot) : s) + ".parts.json";
}

/** The longest version text a part without its own text borrows: a chapter note can run to pages of build notes. */
export const PART_FALLBACK_MAX = 200;

/** A part's text: its own, else the version segment's text when that is short (at most PART_FALLBACK_MAX), else "". */
export function partText(own, versionText) {
  if (own) return String(own);
  const v = String(versionText ?? "");
  return v.length <= PART_FALLBACK_MAX ? v : "";
}

/** True for a parts listing this page can read. */
export function isParts(doc) {
  return Boolean(doc && doc.format === "narrated-video-parts" && doc.version === 1 && Array.isArray(doc.segments));
}

/**
 * The segment rows of a parts listing, in its order, joined by id with the shown version's rows (`versionRows`
 * from segmentRows). A row keeps segmentRows' shape, with `source: "disk"`, the parts times `pa`/`pb`, and the
 * version's film interval `a`/`b`, track and item when the version has the segment (comments anchor there), else
 * `a`/`b` null and `inVersion` false. `changed`: the piece is not the version's (another gen, or new). The film's
 * music slice comes from the version's row: it is that film's music, also under a changed piece.
 */
export function partsRows(parts, versionRows) {
  if (!isParts(parts)) return [];
  const byId = new Map((versionRows || []).map((r) => [r.id, r]));
  return parts.segments.filter((s) => s && typeof s.id === "string" && s.piece && typeof s.piece === "object")
    .map((s) => {
      const v = byId.get(s.id) || null;
      const standIn = s.piece.standIn === true;
      const changed = !v || v.standIn || standIn || v.piece.gen !== s.piece.gen;
      return {
        id: s.id, label: itemLabel(s.id), text: partText(s.text, v ? v.text : ""), source: "disk",
        pa: round3(s.a), pb: round3(s.b), secs: round3(s.b - s.a),
        a: v ? v.a : null, b: v ? v.b : null, track: v ? v.track : null, item: v ? v.item : null,
        piece: s.piece, standIn, inVersion: Boolean(v), changed,
        live: !changed, playable: !standIn, disk: null,  // live false: the music label names the shown film
        accepted: v ? v.accepted : null, acceptedSame: v && !changed ? v.acceptedSame : false,
        since: null, music: standIn || !v ? null : v.music, takes: [],
      };
    });
}

/** Badges of a parts row: stand-in, changed against the shown version, or not in it. */
export function partsBadges(row, version) {
  const v = Number.isInteger(version) ? `v${version}` : "the version";
  if (row.standIn) return [{ kind: "standin", label: "stand-in" }];
  if (!row.inVersion) return [{ kind: "since", label: `not in ${v}`, title: `the segment is not in ${v}: a comment here carries the part's place in its text` }];
  if (row.changed) return [{ kind: "newer", label: `changed since ${v}`, title: `the piece on disk is not the one in ${v}` }];
  return row.accepted && row.acceptedSame ? [{ kind: "accepted", label: `accepted v${row.accepted.version}` }] : [];
}

// A comment on a part on disk. The server keeps only a film anchor (t or a–b, track, item) on the shown
// version, which may not have the part (a new one) or have it shorter (a part that got longer). So the comment's
// text starts with a machine-readable tag of its real place, "[part c11b · 2.300 s · gen 5db23bd3e1f0a9c2]": the
// part id, the time in that piece and the piece's generation. The film anchor is the nearest place in the version.

/** The real place of a comment at piece time t of a parts row: {part, t (clamped to the piece), gen}. */
export function diskPlace(row, t) {
  const v = Number.isFinite(t) ? t : 0;
  const end = Number.isFinite(row.secs) ? row.secs : Infinity;
  return { part: row.id, t: round3(Math.min(Math.max(v, 0), end)), gen: (row.piece && row.piece.gen) || null };
}

/** The tag a disk comment's text starts with. */
export function diskTag(place) {
  return `[part ${place.part} · ${place.t.toFixed(3)} s · gen ${place.gen || "-"}]`;
}

const DISK_TAG = /^\[part (\S+) · (\d+(?:\.\d+)?) s · gen (\S+)\]\s*/;

/** Splits a comment text into its disk place and the rest: {place: {part, t, gen} | null, text}. */
export function parseDiskTag(text) {
  const s = String(text ?? "");
  const m = DISK_TAG.exec(s);
  if (!m) return { place: null, text: s };
  return { place: { part: m[1], t: Number(m[2]), gen: m[3] === "-" ? null : m[3] }, text: s.slice(m[0].length) };
}

/** A tagged text: the tag, a space, the comment. */
export function withDiskTag(place, text) {
  return `${diskTag(place)} ${String(text ?? "").trim()}`;
}

/** Short label of a disk place: "part c11b · 0:02.300 · gen 5db23bd3". */
export function diskLabel(place) {
  return `part ${place.part} · ${formatTime(place.t)}${place.gen ? ` · gen ${place.gen.slice(0, 8)}` : ""}`;
}

/**
 * The film anchor of a comment on a parts row: in the version → its segment item at film time a + t (clamped to
 * the segment); not in it → the end of the nearest version segment before it in `rows` (all the parts rows, in
 * order), else the start of the first version segment; no version segment at all → film time 0.
 */
export function diskAnchor(row, t, rows) {
  if (row.inVersion) return pieceAnchor(row, t);
  const list = rows || [];
  const i = list.findIndex((r) => r.id === row.id);
  for (let k = i - 1; k >= 0; k--) {
    const r = list[k];
    if (r.inVersion) return { t: round3(r.b), track: r.track, item: r.id };
  }
  const first = list.find((r) => r.inVersion);
  return first ? { t: round3(first.a), track: first.track, item: first.id } : { t: 0 };
}

/** The next playable row after `id` (play all), or null at the end. */
export function nextPlayable(rows, id) {
  const i = rows.findIndex((r) => r.id === id);
  for (let k = i + 1; k < rows.length; k++) if (!rows[k].standIn && rows[k].playable !== false) return rows[k];
  return null;
}

// ---------- the film's music under a piece ----------
//
// A piece carries no music: music is a film layer. For a segment of a music run the listing gives
// `music` = {path, a, b}: the film's music stem (path relative to the review folder) and the segment's film
// interval. The segment player plays that slice of the stem in sync with the piece, as one more stem.

/** The slice {a, b, secs} of the film's music stem under a listed segment, or null (no music, or a bad entry). */
export function musicSlice(music) {
  if (!music || typeof music.path !== "string" || !music.path) return null;
  return takeSlice({ slice: music });
}

/**
 * The music stem source of a segment row for the segment player: {track, label, path, slice}, or null. The label
 * names the film when the piece on disk is newer than the shown version (its slice is still that film's).
 */
export function musicSource(row, version) {
  const slice = row && !row.standIn ? musicSlice(row.music) : null;
  if (!slice) return null;
  const label = row.live === false && Number.isInteger(version) ? `Music (film v${version})` : "Music (film)";
  // the server gives this path relative to the review folder already (pieceMedia's paths are the manifest's)
  return { track: "music", label, path: joinPath("", row.music.path), slice };
}

/**
 * Where a stem plays at piece time `t`: {t, play}. A stem without a slice follows the piece; a slice stem plays
 * at slice.a + t and stops at its end (it never plays the next segment's music).
 */
export function stemPosition(slice, t) {
  const v = Number.isFinite(t) ? Math.max(t, 0) : 0;
  if (!slice) return { t: v, play: true };
  return { t: round3(slice.a + Math.min(v, slice.secs)), play: v < slice.secs };
}

/**
 * True when a slice stem's own clock `t` has reached the slice's end: it stops there, not at the next sync. `ended`
 * (the element's own flag) counts as the end too: a slice that ends at the end of the file has b a rounding past
 * the file's duration, which the clock never reaches.
 */
export function pastSlice(slice, t, ended = false) {
  return Boolean(slice) && (ended === true || (Number.isFinite(t) && t >= slice.b));
}

/**
 * The screen window's seek target for a state the main page posted (⧉ Detach video), or null when it is within
 * `drift` of it. A playing master has moved on since it posted at `m.at`: aim at where it is now.
 */
export function screenSeekTarget(m, currentTime, now, drift = 0.25) {
  if (!m || !Number.isFinite(m.t)) return null;
  const late = m.paused ? 0 : Math.max(0, (now - (m.at || now)) / 1000) * (m.rate || 1);
  const target = m.t + late;
  // paused, the screen shows the master's very frame: a frame step (1/25 s) is far below the playing drift
  const limit = m.paused ? PAUSED_DRIFT : drift;
  return Math.abs(currentTime - target) > limit ? target : null;
}

// paused, any real difference is a seek: 5 ms could still straddle a frame boundary; 0.1 ms is float noise
const PAUSED_DRIFT = 0.0001;

/**
 * The BroadcastChannel of one main page and its screen window. Each main page makes its own `id` and passes it
 * in the screen's URL (#id), so two review tabs never answer each other's screen.
 */
export function screenChannel(id) {
  return id ? `video-review-screen:${id}` : "video-review-screen";
}
