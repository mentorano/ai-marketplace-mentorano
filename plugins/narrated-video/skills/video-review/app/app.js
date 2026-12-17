// The video-review page: player, lanes, narration panel, comments, drawing and stem mute; segment mode ("Parts")
// for an `assemble` build. Pure logic is in lib.js; this module only wires it to the DOM and the server API.

import * as api from "./api.js";
import {
  activeItems, anchorLabel, anchorTime, buildAnchor, clampTime, clampView, commentedItems, commentLabel, crossVersion,
  ffmpegCommand, filterComments, findItem, findVersion, formatTime, frameStep, isClosed, itemLabel, itemText, laneLayout,
  manifestDir, mediaUrl, narrationAt, needsNote, sayDiffers, sortComments, statusActions,
  stemSources, trackLabel, versionVideo, viewToStore, wheelZoomFactor, followsPlayhead, zoomFactor, ZOOM_STEP,
  canAccept, canUnaccept, hasPieces, pieceAnchor, pieceMedia, pieceToFilm, segmentBadges, segmentRows, takeInfo,
  takeLabel, takeUrl, unplayableReason, takeSlice, sliceUrl, sliceInfo, musicSource, needsResync, pastSlice, stemPosition,
  screenChannel, partsPath, isParts, partsRows, partsBadges, nextPlayable,
  diskAnchor, diskLabel, diskPlace, parseDiskTag, withDiskTag,
} from "./lib.js";
import { Overlay, renderFramePng } from "./draw.js";
import { StemMixer } from "./stems.js";

// the player's own elements are kept here: while the player sits in the popout window (⧉ Detach video)
// they are not in this document, and getElementById would not find them
const playerEls = Object.fromEntries(["player", "video", "overlay", "media-error", "ffmpeg-cmd", "media-error-detail"]
  .map((id) => [id, document.getElementById(id)]));
const $ = (id) => playerEls[id] || document.getElementById(id);
const video = $("video");
const overlay = new Overlay($("overlay"), video);
const mixer = new StemMixer(video);
const segVideo = $("seg-video");        // segment mode plays one piece in its own player, so the film's state stays

/**
 * The segment player's mixer: StemMixer, plus a stem with a `slice` (the film's music under the piece)
 * plays its stem from slice.a + piece time and is silent past the slice's end. The end is checked on the
 * stem's own clock every frame while it plays (as keepInSlice does): the video's timeupdate comes every ~250 ms,
 * late enough to let the next segment's music through.
 */
class SegmentMixer extends StemMixer {
  load(sources) {
    super.load(sources);
    for (const s of this.stems) {
      if (!s.slice) continue;
      const a = s.audio;
      const stopAtEnd = () => {
        if (!pastSlice(s.slice, a.currentTime)) return false;
        a.pause();
        return true;
      };
      const watch = () => { if (!a.paused && !stopAtEnd()) requestAnimationFrame(watch); };
      a.addEventListener("play", () => requestAnimationFrame(watch));
      a.addEventListener("timeupdate", stopAtEnd);  // also when the tab is hidden and frames stop
    }
  }

  sync(force) {
    if (!this.active) return;
    const v = this.video;
    const still = v.paused || v.ended || v.seeking || v.readyState < 3;
    for (const s of this.stems) {
      const a = s.audio;
      const pos = stemPosition(s.slice, v.currentTime);
      a.playbackRate = v.playbackRate;
      a.volume = v.volume;
      if (force || needsResync(pos.t, a.currentTime)) {
        try { a.currentTime = pos.t; } catch { /* not loaded yet */ }
      }
      // buffering or seeking keeps paused=false while the picture stands still (readyState < 3)
      if (still || !pos.play || pastSlice(s.slice, a.currentTime)) a.pause();
      else if (a.paused) a.play().catch(() => {});
    }
  }
}

const segMixer = new SegmentMixer(segVideo, { alwaysStems: true });  // the piece's PCM mix may not play

const VIEW_KEY = "video-review.view-secs";
const FILTER_KEY = "video-review.comment-filters";
const DEFAULT_VIEW_SECS = 60;  // the lanes open zoomed to a minute, so short items are wide enough to read

/** The two comment toggles, kept per browser: closed comments stay hidden until the owner shows them. */
function loadToggles() {
  try {
    const v = JSON.parse(localStorage.getItem(FILTER_KEY)) || {};
    return { showClosed: v.showClosed === true, hideStale: v.hideStale === true };
  } catch {
    return { showClosed: false, hideStale: false };
  }
}

function loadViewSecs() {
  try {
    const v = Number(localStorage.getItem(VIEW_KEY));
    return v > 0 ? v : DEFAULT_VIEW_SECS;
  } catch {
    return DEFAULT_VIEW_SECS;
  }
}

const state = {
  session: null,
  review: null,
  shown: null,          // version number shown
  manifest: null,       // manifest of the shown version (null: external or missing)
  manifests: new Map(), // version → manifest cache
  selectedItem: null,   // item id highlighted in the lanes
  selectedComment: null,
  form: null,           // {mode, id, kind, t, a, b, track, item, drawing, original}
  drawing: false,
  rangeIn: null,
  rangeOut: null,
  filter: { status: "all", version: "all", ...loadToggles() },
  versionToken: 0,      // bumps on every version switch; a stale async step checks it
  overlayT: null,       // time of the frame whose shapes the overlay shows
  noteDraft: null,      // {id, status, note} of a status change whose save failed
  saving: false,
  viewSecs: loadViewSecs(), // seconds the lanes show at once (the zoom; Infinity = the whole video), kept per browser
  followT: undefined,       // playhead time the lanes last followed: a re-render while paused keeps the scroll
  // segment mode: on, the GET /api/segments listing of the shown version (null: not loaded), the selected
  // segment id, the piece video loaded in the segment player, an accept/undo in flight; the source of the rows
  // ("version": this version's pieces, "disk": the parts listing <video>.parts.json), that listing, play all
  seg: { on: false, listing: null, selected: null, src: null, key: null, busy: false,
    source: "version", parts: null, partsDir: "", auto: false, mutes: {}, onlyChanged: false, picked: false },
};

// ---------- helpers ----------

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "text") node.textContent = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

function showError(err) {
  $("banner-text").textContent = err instanceof Error ? err.message : String(err);
  $("banner").hidden = false;
}
$("banner-close").addEventListener("click", () => { $("banner").hidden = true; });

function duration() {
  return Number.isFinite(video.duration) && video.duration > 0
    ? video.duration
    : (state.manifest && state.manifest.duration) || (state.session && state.session.media && state.session.media.duration) || 0;
}

function step() {
  return frameStep(state.manifest, state.session && state.session.media);
}

function seek(t) {
  video.currentTime = clampTime(t, duration());
  tick();
}

function isExternal() {
  return state.review && state.review.subject && state.review.subject.type === "external";
}

function versions() {
  return (state.session && state.session.versions) || (state.review && state.review.versions) || [];
}

/** Opens the note dialog; resolves to the note text, or null when cancelled. */
function askNote(title, required, initial = "") {
  const dlg = $("note-dialog");
  $("note-title").textContent = title + (required ? " A note is required." : " Note (optional):");
  const text = $("note-text");
  text.value = initial;
  text.required = required;
  dlg.returnValue = "";  // Esc closes without a value; a stale "ok" must not count
  dlg.showModal();
  text.focus();
  return new Promise((resolve) => {
    dlg.addEventListener("close", () => {
      resolve(dlg.returnValue === "ok" ? text.value.trim() : null);
    }, { once: true });
  });
}

// ---------- loading ----------

async function init() {
  try {
    const s = await api.getSession();
    state.session = s;
    state.review = s.review;
    const current = s.review.current_version || 1;
    state.manifests.set(current, s.manifest || null);
    buildVersionControls();
    await showVersion(current);
  } catch (err) {
    showError(err);
  }
}

async function refresh() {
  const s = await api.getSession();
  state.session = s;
  state.review = s.review;
  buildVersionControls();
  renderComments();
  renderLanes();
  renderSegList();
}

function buildVersionControls() {
  const list = versions();
  const sel = $("version-select");
  sel.replaceChildren(...list.map((v) =>
    el("option", { value: v.n, text: `v${v.n}${v.n === state.review.current_version ? " (current)" : ""}` })));
  if (state.shown) sel.value = state.shown;
  $("version-box").hidden = list.length < 2;
  const fv = $("filter-version");
  const keep = fv.value;
  fv.replaceChildren(el("option", { value: "all", text: "All versions" }),
    ...list.map((v) => el("option", { value: v.n, text: `v${v.n}` })));
  fv.value = [...fv.options].some((o) => o.value === keep) ? keep : "all";
  fv.hidden = list.length < 2;
  const pending = state.review.pending;
  $("pending-tag").hidden = !pending;
  $("pending-tag").textContent = pending ? `v${pending} rebuild pending` : "";
  const subject = state.review.subject || {};
  const name = subject.video || subject.manifest || "Video review";
  $("title").textContent = name.split("/").pop();
  document.title = `Review: ${name.split("/").pop()}`;
}

async function loadManifest(n) {
  if (isExternal()) return null;
  if (state.manifests.has(n)) return state.manifests.get(n);
  try {
    const manifest = await api.getManifest(n);
    state.manifests.set(n, manifest);
    return manifest;
  } catch (err) {
    // 404 = the version has no manifest (cached); anything else may pass, so it is retried next time
    if (err.status === 404) state.manifests.set(n, null);
    else showError(err);
    return null;
  }
}

/** Shows version n: its video, lanes and stems. Resolves once the video's metadata is loaded. */
async function showVersion(n) {
  const token = ++state.versionToken;
  const manifest = await loadManifest(n);
  if (token !== state.versionToken) return false;  // a later switch won
  state.shown = n;
  state.manifest = manifest;
  state.selectedItem = null;
  Object.assign(state.seg, { listing: null, selected: null });
  syncSegMode();
  $("version-select").value = n;
  $("draft-tag").hidden = !(manifest && manifest.draft);
  cancelDraw();
  hideOverlay();

  const sources = manifest ? stemSources(manifest, manifestDir(state.review, n)) : [];
  mixer.load(sources);
  renderStems();

  const path = versionVideo(state.review, n, manifest);
  $("media-error").hidden = true;
  state.videoPath = path;
  const loaded = new Promise((resolve) => {
    const done = () => { video.removeEventListener("loadedmetadata", done); video.removeEventListener("error", done); resolve(); };
    video.addEventListener("loadedmetadata", done);
    video.addEventListener("error", done);
  });
  if (path) {
    video.src = mediaUrl(path);
    video.playbackRate = Number($("speed").value);
  } else {
    showError(`version ${n} has no video`);
  }
  renderLanes();
  renderComments();
  tick();
  if (path) await loaded;
  return token === state.versionToken;
}

video.addEventListener("error", () => {
  if (!video.error) return;
  $("ffmpeg-cmd").textContent = ffmpegCommand(state.videoPath);
  $("media-error-detail").textContent = `${state.videoPath || ""} (media error ${video.error.code}${video.error.message ? ": " + video.error.message : ""})`;
  $("media-error").hidden = false;
});
video.addEventListener("loadedmetadata", () => { overlay.fit(); tick(); renderLanes(); });

function hideOverlay() {
  overlay.clear();
  state.overlayT = null;
}

function showOverlay(shapes, t) {
  overlay.show(shapes);
  state.overlayT = t;
}

// shapes belong to one frame: hide them once the paused video moves to another
video.addEventListener("seeked", () => {
  if (state.drawing || state.overlayT === null) return;
  if (Math.abs(video.currentTime - state.overlayT) > step() / 2) hideOverlay();
});

$("version-select").addEventListener("change", (e) => {
  showVersion(Number(e.target.value)).catch(showError);
});

// ---------- player ----------

function togglePlay() {
  if (state.drawing) return;
  if (video.paused || video.ended) {
    video.play().catch((err) => { if (err.name !== "AbortError") showError(err); });
  }
  else video.pause();
}

function frameMove(dir) {
  if (state.drawing) return;
  video.pause();
  seek(video.currentTime + dir * step());
}

$("play").addEventListener("click", togglePlay);
$("step-back").addEventListener("click", () => frameMove(-1));
$("step-fwd").addEventListener("click", () => frameMove(1));
$("speed").addEventListener("change", (e) => {
  // defaultPlaybackRate survives a version switch (a new src resets playbackRate)
  video.defaultPlaybackRate = video.playbackRate = Number(e.target.value);
});
$("scrub").addEventListener("input", (e) => {
  if (state.drawing) return;
  seek((Number(e.target.value) / 1000) * duration());
});
video.addEventListener("click", togglePlay);
video.addEventListener("play", () => { if (!state.drawing) hideOverlay(); $("play").textContent = "❚❚"; loop(); });
video.addEventListener("pause", () => { $("play").textContent = "▶"; tick(); });
video.addEventListener("timeupdate", tick);
video.addEventListener("seeked", tick);

function loop() {
  tick();
  if (!video.paused && !video.ended) requestAnimationFrame(loop);
}

/** Updates everything that follows the playhead. */
function tick() {
  const t = video.currentTime || 0;
  const d = duration();
  $("time").textContent = `${formatTime(t)} / ${formatTime(d)}`;
  if (document.activeElement !== $("scrub")) $("scrub").value = d ? Math.round((t / d) * 1000) : 0;
  const ph = $("playhead");
  if (ph) ph.style.setProperty("--p", d ? String(t / d) : "0");
  if (followsPlayhead(!video.paused && !video.ended, t, state.followT)) followPlayhead(t);
  state.followT = t;
  if (state.manifest) {
    const active = new Set(Object.values(activeItems(state.manifest, t)));
    for (const node of document.querySelectorAll(".item")) {
      node.classList.toggle("active", active.has(node.dataset.id));
    }
    renderNarration(t);
  } else {
    $("narration").hidden = true;
  }
}

function renderNarration(t) {
  const { current, next } = narrationAt(state.manifest, t);
  const box = $("narration");
  const hasTrack = (state.manifest.tracks || []).some((tr) => tr.kind === "narration");
  box.hidden = !hasTrack;
  if (!hasTrack) return;
  $("narr-current").textContent = current ? itemText(current.id, current.text) : "…";
  $("narr-say").textContent = current && sayDiffers(current) ? `says: ${current.say}` : "";
  $("narr-next").textContent = next ? itemText(next.id, next.text) : "";
}

// ---------- stems ----------

function renderStems() {
  const box = $("stem-toggles");
  box.replaceChildren(...mixer.stems.map((s) => el("label", { class: "toggle" },
    el("input", { type: "checkbox", checked: s.on, disabled: mixer.screen,
      onchange: (e) => mixer.set(s.track, e.target.checked) }),
    s.label)));
  $("stems").hidden = !mixer.stems.length;
  // the screen window plays the video's full sound; the toggles wait here until it closes
  $("stems").title = mixer.screen ? "The sound plays in the detached window, with every track; close it to mute" : "";
}

// ---------- lanes ----------

function renderLanes() {
  const root = $("lanes");
  const d = duration();
  // the lanes show the shown version's comments; closed ones only when the owner asks for them
  const shownComments = (state.review ? state.review.comments || [] : [])
    .filter((c) => c.version === state.shown && (state.filter.showClosed || !isClosed(c)));
  const rows = [];

  // comment markers: works for external videos too
  if (d) {
    const marks = shownComments.map((c) => {
      const a = c.anchor || {};
      const isRange = Number.isFinite(a.a) && Number.isFinite(a.b);
      const left = (anchorTime(a) / d) * 100;
      const width = isRange ? Math.max(((a.b - a.a) / d) * 100, 0.3) : 0;
      return el("div", {
        class: `cmark ${isRange ? "range" : "point"} st-${c.status}`,
        style: `left:${left}%;${isRange ? `width:${width}%` : ""}`,
        title: `${commentLabel(c.id)}: ${c.text}`,
        onclick: (e) => { e.stopPropagation(); openComment(c); },
      });
    });
    rows.push(laneRow("Comments", false, 1, marks, "comments-lane"));
  }

  if (state.manifest) {
    const counts = commentedItems(shownComments, state.shown);
    for (const lane of laneLayout(state.manifest, d)) {
      const blocks = lane.items.map(({ item, row, left, width }) => el("div", {
        class: `item kind-${lane.track.kind}${item.id === state.selectedItem ? " selected" : ""}`,
        "data-id": item.id,
        style: `left:${left}%;width:${width}%;top:${row * 26 + 2}px`,
        title: itemTooltip(item),
        onclick: (e) => { e.stopPropagation(); selectItem(item); },
      },
      counts.has(item.id) ? el("span", { class: "marker", title: `${counts.get(item.id)} comment(s)`, text: counts.get(item.id) }) : null,
      el("span", { class: "label", text: itemText(item.id, item.text) || itemLabel(item.id) }),
      el("button", {
        class: "add", type: "button", title: "Comment on this element", text: "+",
        onclick: (e) => { e.stopPropagation(); openNewComment({ kind: "item", track: lane.track.id, item }); },
      })));
      rows.push(laneRow(trackLabel(lane.track), lane.estimated, lane.rows, blocks));
    }
  }

  const keep = root.scrollLeft;  // a re-render (a saved comment) keeps the zoom and the scroll
  if (rows.length) {
    root.replaceChildren(el("div", { id: "lanes-inner", class: "lanes-inner", style: `--zoom:${zoomFactor(state.viewSecs, d)}` },
      ...rows, el("div", { id: "playhead", class: "playhead" })));
    root.scrollLeft = keep;
  } else root.replaceChildren();
  renderZoom();
  renderItemInfo();
  tick();
}

// ---------- lanes zoom ----------

/** The time area of the lanes: its left edge in the scroll content and its width at zoom 1, in px. */
function laneGeometry() {
  const root = $("lanes");
  const labelW = parseFloat(getComputedStyle(root).getPropertyValue("--label-w")) || 0;
  return { root, labelW, panelW: Math.max(root.clientWidth - labelW, 1) };
}

/**
 * An explicit zoom by the user (buttons, keys, Ctrl+wheel, Fit): sets and remembers `viewSecs`. A zoom out to the
 * whole clip is remembered as "the whole video", never as the clip's length, so the next long video opens wide.
 */
function zoomTo(viewSecs, focusT) {
  const d = duration();
  if (!$("lanes-inner") || !d) return;
  state.viewSecs = viewToStore(viewSecs, d);
  try { localStorage.setItem(VIEW_KEY, String(state.viewSecs)); } catch { /* a private window: the zoom is not kept */ }
  applyZoom(focusT);
}

/** Applies the zoom `state.viewSecs` to the lanes and keeps the time `focusT` where it is on screen. Stores nothing. */
function applyZoom(focusT = video.currentTime || 0) {
  const inner = $("lanes-inner");
  const d = duration();
  if (!inner || !d) return;
  const { root, panelW } = laneGeometry();
  const oldZoom = Number(inner.style.getPropertyValue("--zoom")) || 1;
  const zoom = zoomFactor(state.viewSecs, d);
  // where focusT is on screen now; when it is out of view, put it at a fifth of the panel
  let x = (focusT / d) * panelW * oldZoom - root.scrollLeft;
  if (x < 0 || x > panelW) x = panelW * 0.2;
  inner.style.setProperty("--zoom", String(zoom));
  root.scrollLeft = (focusT / d) * panelW * zoom - x;
  renderZoom();
}

function renderZoom() {
  const d = duration();
  $("zoom").hidden = !$("lanes-inner") || !d;
  if (!d) return;
  const zoom = zoomFactor(state.viewSecs, d);
  $("zoom-label").textContent = zoom <= 1.0001 ? "the whole video" : `${formatTime(clampView(state.viewSecs, d))} in view`;
}

/** While zoomed, scrolls the lanes so the playhead stays in view. */
function followPlayhead(t) {
  const inner = $("lanes-inner");
  const d = duration();
  if (!inner || !d || zoomFactor(state.viewSecs, d) <= 1) return;
  const { root, panelW } = laneGeometry();
  const x = (t / d) * panelW * zoomFactor(state.viewSecs, d) - root.scrollLeft;
  if (x < 0 || x > panelW - 8) root.scrollLeft += x - panelW * 0.2;
}

function zoomBy(factor, focusT) {
  zoomTo(clampView(state.viewSecs, duration()) / factor, focusT);
}

$("zoom-in").addEventListener("click", () => zoomBy(ZOOM_STEP));
$("zoom-out").addEventListener("click", () => zoomBy(1 / ZOOM_STEP));
$("zoom-fit").addEventListener("click", () => zoomTo(Infinity));
$("lanes").addEventListener("wheel", (e) => {
  const d = duration();
  if (!d || !$("lanes-inner")) return;
  if (e.ctrlKey || e.metaKey) {
    // zoom around the time under the mouse
    const { root, labelW, panelW } = laneGeometry();
    const x = e.clientX - root.getBoundingClientRect().left - labelW + root.scrollLeft;
    const focusT = Math.min(Math.max((x / (panelW * zoomFactor(state.viewSecs, d))) * d, 0), d);
    const factor = wheelZoomFactor(e.deltaY, e.deltaMode);  // a pinch zooms smoothly, a mouse notch by a step
    if (factor !== 1) zoomBy(factor, focusT);
    e.preventDefault();
  } else if (Math.abs(e.deltaY) > Math.abs(e.deltaX) && zoomFactor(state.viewSecs, d) > 1) {
    $("lanes").scrollLeft += e.deltaY;
    e.preventDefault();
  }
}, { passive: false });
window.addEventListener("resize", () => applyZoom());  // re-fits the same zoom; stores nothing

// ---------- the selected element ----------

/** The element in the comment form, else the one selected in the lanes, in full on the right. */
function renderItemInfo() {
  const box = $("item-info");
  const f = state.form;
  const id = f && (f.kind === "item" || f.kind === "piece") && f.item ? f.item.id : state.selectedItem;
  const found = findItem(state.manifest, id);
  box.hidden = !found;
  if (!found) { box.replaceChildren(); return; }
  const { track, item } = found;
  const parent = item.parent ? findItem(state.manifest, item.parent) : null;
  const meta = [];
  if (sayDiffers(item)) meta.push(`says: ${item.say}`);
  if (item.voice) meta.push(`voice: ${item.voice}`);
  if (parent) meta.push(`in ${itemLabel(parent.item.id)}: ${itemText(parent.item.id, parent.item.text)}`);
  const commenting = f && (f.kind === "item" || f.kind === "piece") && f.item && f.item.id === item.id;
  // replaceChildren, unlike el(), would turn a null child into the text "null"
  box.replaceChildren(...[
    el("div", { class: "ii-head" },
      el("span", { class: "tag", text: trackLabel(track) }),
      el("strong", { text: itemLabel(item.id) }),
      el("span", { class: "anchor", text: `${formatTime(item.a)} – ${formatTime(item.b)} (${(item.b - item.a).toFixed(1)} s)` })),
    el("div", { class: "ii-text", text: itemText(item.id, item.text) || "(no text)" }),
    meta.length ? el("div", { class: "ii-meta", text: meta.join("\n") }) : null,
    item.ref ? el("div", { class: "ii-ref", text: `${item.ref.file} ${item.ref.path}` }) : null,
    commenting ? null : el("div", { class: "form-actions" },
      el("button", { type: "button", text: "Comment on this element",
        onclick: () => openNewComment({ kind: "item", track: track.id, item }) })),
  ].filter(Boolean));
}

function itemTooltip(item) {
  const lines = [`${itemLabel(item.id)}  ${formatTime(item.a)} – ${formatTime(item.b)}`, itemText(item.id, item.text)];
  if (sayDiffers(item)) lines.push(`says: ${item.say}`);
  if (item.voice) lines.push(`voice: ${item.voice}`);
  if (item.ref) lines.push(`${item.ref.file} ${item.ref.path}`);
  return lines.join("\n");
}

function laneRow(label, estimated, nrows, children, extra = "") {
  const area = el("div", {
    class: "lane-area", style: `height:${nrows * 26 + 4}px`,
    onclick: (e) => {
      if (state.drawing) return;
      const r = e.currentTarget.getBoundingClientRect();
      seek(((e.clientX - r.left) / r.width) * duration());
    },
  }, children);
  return el("div", { class: `lane ${extra}` },
    el("div", { class: "lane-label" }, label, estimated ? el("span", { class: "tag approx", title: "estimated times", text: "≈" }) : null),
    area);
}

function selectItem(item) {
  if (state.drawing) return;
  state.selectedItem = item.id;
  for (const node of document.querySelectorAll(".item")) node.classList.toggle("selected", node.dataset.id === item.id);
  seek(item.a);
  renderItemInfo();
}

// ---------- comment form ----------

/**
 * Opens the new-comment form, or re-anchors the open one. `focus: false` (the `i`/`o` keys) leaves the focus
 * where it is, so the keys that follow (`o`, space, `,` `.`) still drive the player and are not typed.
 */
function openNewComment({ kind, track, item, t: pieceT, row, focus = true } = {}) {
  if (state.saving || state.drawing) return;  // finish or cancel the drawing first
  const t = video.currentTime || 0;
  const f = state.form;
  if (f && f.mode === "new") {
    // the form is already open: re-anchor it, keep the typed text (and the drawing on the same version)
    rebindVersion(f);
    if (kind === "item") Object.assign(f, { kind, track, item, t: item.a });
    else if (kind === "piece") Object.assign(f, { kind, track, item, t: pieceT, row });
    else if (kind === "point") Object.assign(f, { kind, t });
    renderForm();
    if (focus) $("form-text").focus();
    return;
  }
  state.form = {
    mode: "new", id: null, version: state.shown, kind: kind || "point", t, a: state.rangeIn, b: state.rangeOut,
    track: track || null, item: item || null, drawing: null,
  };
  if (kind === "item") state.form.t = item.a;
  if (kind === "piece") Object.assign(state.form, { t: pieceT, row });  // t is piece time; the anchor maps it to film time
  $("form-text").value = "";
  renderForm();
  if (focus) $("form-text").focus();
}

/** A new comment re-anchored on another version belongs to that version; its old drawing does not. */
function rebindVersion(f) {
  if (f.mode !== "new" || f.version === state.shown) return;
  f.version = state.shown;
  if (f.drawing) { f.drawing = null; hideOverlay(); }
  // a part on disk keeps its place: it is joined again with the newly shown version (its film anchor follows)
  if (f.kind === "piece" && f.row && f.row.source === "disk") {
    const row = partsAll().find((r) => r.id === f.row.id);
    if (row) { Object.assign(f, { row, item: row.item, track: row.track }); return; }
  }
  // positional ids: the same id on another version may be another element, so the item is dropped
  if (f.item) {
    if (f.kind === "piece") f.t = pieceToFilm(f.row, f.t);
    if (f.kind === "item" || f.kind === "piece") f.kind = "point";
    f.item = null; f.track = null; f.row = null;
  }
}

function openEditComment(c) {
  if (state.saving || state.drawing) return;  // the drawing belongs to the open form
  const a = c.anchor || {};
  const isRange = Number.isFinite(a.a) && Number.isFinite(a.b);
  state.form = {
    mode: "edit", id: c.id, version: c.version,
    kind: a.item ? "item" : isRange ? "range" : "point",
    t: anchorTime(a), a: isRange ? a.a : null, b: isRange ? a.b : null,
    track: a.track || null, item: a.item ? { id: a.item, a: a.a, b: a.b, text: a.item_text } : null,
    drawing: null, original: c, disk: parseDiskTag(c.text).place,
  };
  $("form-text").value = parseDiskTag(c.text).text;  // the tag of a disk comment is kept, not edited
  renderForm();
  $("form-text").focus();
}

function closeForm() {
  if (state.saving) return;
  state.form = null;
  state.rangeIn = state.rangeOut = null;
  $("form").hidden = true;
  if (!state.drawing) hideOverlay();
  renderItemInfo();
}

function formAnchor() {
  const f = state.form;
  if (f.kind === "piece") return f.row.source === "disk" ? diskAnchor(f.row, f.t, partsAll()) : pieceAnchor(f.row, f.t);
  return buildAnchor({ kind: f.kind, t: f.t, a: f.a, b: f.b, track: f.track, item: f.item });
}

/** The real place of the form's comment on a part on disk, or null. */
function formDisk(f) {
  if (f.kind === "piece" && f.row && f.row.source === "disk") return diskPlace(f.row, f.t);
  return f.disk || null;
}

function renderForm() {
  const f = state.form;
  renderItemInfo();
  if (!f) { $("form").hidden = true; return; }
  $("form").hidden = false;
  $("form-title").textContent = f.mode === "new" ? `New comment on v${f.version}` : `Edit ${commentLabel(f.id)}`;
  $("form-anchor").textContent = f.kind === "range" && !(Number.isFinite(f.a) && Number.isFinite(f.b))
    ? `in ${Number.isFinite(f.a) ? formatTime(f.a) : "–"} · out ${Number.isFinite(f.b) ? formatTime(f.b) : "–"}`
    : formDisk(f) ? `${diskLabel(formDisk(f))} · film v${f.version} ${anchorLabel(formAnchor())}`
      : anchorLabel(formAnchor()) + (f.kind === "piece" ? ` (piece ${formatTime(f.t)})` : "");
  $("form-anchor-kind").hidden = f.kind === "piece" || state.seg.on;  // they read the hidden film's time
  $("form-draw").hidden = f.kind === "piece" || state.seg.on;  // drawing works on the film player only
  for (const b of $("form-anchor-kind").querySelectorAll("button")) {
    b.classList.toggle("on", b.dataset.kind === f.kind);
    if (b.dataset.kind === "item") b.hidden = !f.item;
    b.disabled = f.mode === "edit" && (f.kind === "item" || b.dataset.kind === "item");
  }
  $("form-item").textContent = f.kind === "piece" && f.row && f.row.source === "disk"
    ? `Part on disk ${f.row.label}${f.row.text ? `: ${itemText(f.row.id, f.row.text)}` : ""}`
    : (f.kind === "item" || f.kind === "piece") && f.item ? `Element ${itemLabel(f.item.id)}: ${itemText(f.item.id, f.item.text)}` : "";
  $("form-drawing").replaceChildren();
  if (f.drawing) {
    $("form-drawing").append(`Drawing: ${f.drawing.shapes.length} shape(s) at ${formatTime(f.drawing.t)} `,
      el("button", { type: "button", class: "link", text: "remove", onclick: () => { f.drawing = null; hideOverlay(); renderForm(); } }));
  } else if (f.mode === "edit" && f.original.frame && f.original.frame.image) {
    $("form-drawing").textContent = "Has a frame drawing; Draw… replaces it.";
  }
}

$("form-anchor-kind").addEventListener("click", (e) => {
  const kind = e.target.dataset && e.target.dataset.kind;
  if (!kind || !state.form || state.saving) return;
  const f = state.form;
  rebindVersion(f);
  f.kind = kind;
  if (kind === "point") f.t = video.currentTime || 0;
  if (kind === "range") {
    if (!Number.isFinite(f.a)) f.a = video.currentTime || 0;
  }
  renderForm();
});

function setRange(which) {
  const t = video.currentTime || 0;
  if (state.saving) return;
  // a focused checkbox or button would take the space that follows (a ticked toggle, not play): keys go to the page
  if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur();
  if (!state.form) openNewComment({ kind: "range", focus: false });  // the owner clicks the text box to type
  const f = state.form;
  if (f.mode === "edit" && f.kind === "item") return;
  rebindVersion(f);
  f.kind = "range";
  if (which === "in") { f.a = t; state.rangeIn = t; } else { f.b = t; state.rangeOut = t; }
  renderForm();
}

$("form-cancel").addEventListener("click", () => { cancelDraw(); closeForm(); });
$("form-draw").addEventListener("click", () => startDraw());
$("form").addEventListener("submit", (e) => { e.preventDefault(); saveForm(); });

function anchorChanged(f) {
  const o = f.original.anchor || {};
  const n = formAnchor();
  const same = (x, y) => (x ?? null) === (y ?? null);
  return !(same(o.t, n.t) && same(o.a, n.a) && same(o.b, n.b));
}

/** Time of the frame the server records for this comment's drawing (it takes it from the anchor). */
function frameTime(f) {
  const prev = f.mode === "edit" && f.original && f.original.frame;
  if (prev && Number.isFinite(prev.t)) return prev.t;
  return anchorTime(formAnchor());
}

function lockForm(on) {
  state.saving = on;
  $("form-text").readOnly = on;
  for (const b of $("form").querySelectorAll("button")) b.disabled = on;
  if (!on) renderForm();
}

async function saveForm() {
  if (state.saving) return;
  if (state.drawing) {
    // Save pressed while drawing: take the drawing first
    await finishDraw();
    if (state.drawing) return;
  }
  const f = state.form;
  if (!f) return;
  const typed = $("form-text").value.trim();
  if (!typed) { showError("the comment text is empty"); return; }
  const disk = formDisk(f);
  const text = disk ? withDiskTag(disk, typed) : typed;  // a part on disk: its real place leads the text
  if (f.kind === "range" && !(Number.isFinite(f.a) && Number.isFinite(f.b))) {
    showError("set both range ends with i and o"); return;
  }
  if (f.drawing && Math.abs(f.drawing.t - frameTime(f)) > 0.0015) {
    showError(`the drawing is on ${formatTime(f.drawing.t)} but the comment's frame is ${formatTime(frameTime(f))}; remove the drawing and draw again`);
    return;
  }
  lockForm(true);
  try {
    let id = f.id;
    if (f.mode === "new") {
      const stored = await api.createComment({ version: f.version, anchor: formAnchor(), text });
      id = stored.id;
      // from here on the comment exists: a retry must update it, not create a second one
      Object.assign(f, { mode: "edit", id, original: stored });
    } else {
      const body = { text };
      if (f.kind !== "item" && anchorChanged(f)) body.anchor = formAnchor();
      await api.updateComment(id, body);
    }
    if (f.drawing) {
      await api.uploadFrame(id, f.drawing.blob);
      await api.updateComment(id, { frame: { shapes: f.drawing.shapes } });
      f.drawing = null;
    }
    state.selectedComment = id;
    lockForm(false);
    if (state.form === f) closeForm();
    await refresh();
  } catch (err) {
    showError(err);
  } finally {
    if (state.saving) lockForm(false);
  }
}

// ---------- drawing ----------

function seekAndWait(t) {
  if (Math.abs(video.currentTime - t) < 0.001) return Promise.resolve();
  return new Promise((resolve) => {
    video.addEventListener("seeked", () => resolve(), { once: true });
    video.currentTime = clampTime(t, duration());
  });
}

async function startDraw() {
  if (state.seg.on) return;  // drawing works on the film player only
  if (state.drawing || state.saving || !video.videoWidth || !$("media-error").hidden) return;
  if (state.form && state.form.version !== state.shown) {
    showError(`switch to v${state.form.version} to draw for this comment`);
    return;
  }
  video.pause();
  if (!state.form) openNewComment({ kind: "point" });
  const f = state.form;
  // the server records the drawing's frame at the anchor time, so draw exactly there;
  // a new point comment instead moves its anchor to the frame drawn on
  if (f.mode === "new" && f.kind === "point") f.t = video.currentTime;
  else if (f.mode === "new" && f.kind === "range") { if (Number.isFinite(f.a)) await seekAndWait(Math.min(f.a, Number.isFinite(f.b) ? f.b : f.a)); }
  else await seekAndWait(frameTime(f));
  if (state.form !== f) return;
  state.drawing = true;
  $("draw-bar").hidden = false;
  overlay.start(state.form.drawing ? state.form.drawing.shapes : []);
  overlay.labelSource = () => {
    const v = $("shape-label").value;
    $("shape-label").value = "";
    return v;
  };
}

function cancelDraw() {
  if (!state.drawing) return;
  state.drawing = false;
  $("draw-bar").hidden = true;
  if (state.form && state.form.drawing) showOverlay(state.form.drawing.shapes, state.form.drawing.t);
  else hideOverlay();
}

async function finishDraw() {
  const shapes = overlay.shapes.slice();
  if (!shapes.length) { cancelDraw(); return; }
  try {
    const blob = await renderFramePng(video, shapes);
    state.form.drawing = { shapes, blob, t: video.currentTime };
    // a new point comment sits on the drawn frame (the server takes frame.t from the anchor)
    if (state.form.mode === "new" && state.form.kind === "point") state.form.t = video.currentTime;
    state.drawing = false;
    $("draw-bar").hidden = true;
    showOverlay(shapes, state.form.drawing.t);
    renderForm();
    $("form-text").focus();
  } catch (err) {
    showError(err);
  }
}

$("draw-btn").addEventListener("click", startDraw);
$("draw-undo").addEventListener("click", () => overlay.undo());
$("draw-cancel").addEventListener("click", cancelDraw);
$("draw-done").addEventListener("click", finishDraw);
for (const b of document.querySelectorAll("[data-tool]")) {
  b.addEventListener("click", () => {
    overlay.tool = b.dataset.tool;
    for (const o of document.querySelectorAll("[data-tool]")) o.classList.toggle("on", o === b);
  });
}

// ---------- screen: the video on another screen (⧉ Detach video) ----------
// The button opens a normal browser window (screen.html) with only the video; there a click goes full screen on
// the external monitor, while this page keeps the timeline and comments. This page is the master: it posts
// {t, paused, rate, src} over a BroadcastChannel on every change and every 500 ms while playing; the screen page
// follows and plays the sound, so this page is silent while a screen is connected (hello / bye): the video is
// muted and the stems do not play (mixer.setScreen).

// this page's own channel: two review tabs on one server must not drive, or mute for, each other's screen
const screenId = (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2)).replace(/-/g, "");
const screenBus = typeof BroadcastChannel === "function" ? new BroadcastChannel(screenChannel(screenId)) : null;
const screenLink = { win: null, connected: false };

function postScreen() {
  if (!screenBus || !screenLink.connected) return;
  screenBus.postMessage({
    type: "state", t: video.currentTime || 0, paused: video.paused || video.ended,
    rate: video.playbackRate, src: video.currentSrc || video.getAttribute("src") || "", at: Date.now(),
  });
}

function renderScreen() {
  $("popout-btn").textContent = screenLink.connected ? "Close screen" : "⧉ Detach video";
  renderStems();
}

if (screenBus) {
  screenBus.addEventListener("message", (e) => {
    const m = e.data || {};
    if (m.type === "hello") {
      screenLink.connected = true;
      mixer.setScreen(true);  // this page goes silent: video and stems
      renderScreen();
      postScreen();
    } else if (m.type === "bye") {
      screenLink.connected = false;
      screenLink.win = null;
      mixer.setScreen(false);
      renderScreen();
    }
  });
  for (const ev of ["play", "pause", "seeked", "ratechange", "loadedmetadata", "ended"]) {
    video.addEventListener(ev, postScreen);
  }
  setInterval(() => { if (!video.paused) postScreen(); }, 500);
  addEventListener("pagehide", () => { if (screenLink.win) screenLink.win.close(); });
}

function togglePopout() {
  if (screenLink.connected && screenLink.win && !screenLink.win.closed) { screenLink.win.close(); return; }
  screenLink.win = window.open(`/app/screen.html#${screenId}`, `vr-screen-${screenId}`, "popup=yes,width=1280,height=720");
  if (!screenLink.win) showError("The browser blocked the new window: allow pop-up windows for this page.");
}

$("popout-btn").hidden = !screenBus;
$("popout-btn").title = "Opens the video in a new window: move it to the other screen and click in it for full screen (p)";
$("popout-btn").addEventListener("click", togglePopout);

// ---------- comment list ----------

$("filter-status").value = state.filter.status;
$("filter-status").addEventListener("change", (e) => { state.filter.status = e.target.value; renderComments(); });
$("filter-version").addEventListener("change", (e) => { state.filter.version = e.target.value; renderComments(); });
for (const [key, id] of [["showClosed", "filter-closed"], ["hideStale", "filter-stale"]]) {
  const box = $(id);
  box.checked = state.filter[key];
  box.addEventListener("change", () => {
    state.filter[key] = box.checked;
    const { showClosed, hideStale } = state.filter;
    try { localStorage.setItem(FILTER_KEY, JSON.stringify({ showClosed, hideStale })); } catch { /* a private window: not kept */ }
    renderComments();
    renderLanes();
  });
}
$("comment-btn").addEventListener("click", () => openNewComment({ kind: "point" }));

function renderComments() {
  if (!state.review) return;
  const all = state.review.comments || [];
  const list = sortComments(filterComments(all, state.filter, state.shown));
  $("count").textContent = `${list.length} of ${all.length}`;
  $("comments").replaceChildren(...(list.length ? list.map(commentNode)
    : [el("li", { class: "empty muted", text: all.length ? "No comments match the filter." : "No comments yet. Press c to add one." })]));
}

function commentNode(c) {
  const rel = crossVersion(c, state.shown, state.manifest);
  const a = c.anchor || {};
  const aTrack = a.track && state.manifest ? (state.manifest.tracks || []).find((t) => t.id === a.track) : null;
  const aTrackLabel = aTrack ? trackLabel(aTrack) : a.track;
  const { place, text } = parseDiskTag(c.text);  // a comment on a part on disk: its real place
  const node = el("li", {
    class: `comment st-${c.status}${rel.other ? " other" : ""}${c.id === state.selectedComment ? " selected" : ""}`,
    "data-id": c.id,
    onclick: () => openComment(c),
  },
  el("div", { class: "c-head" },
    el("strong", { text: commentLabel(c.id) }),
    el("span", { class: "anchor", text: place ? diskLabel(place) : anchorLabel(a), title: place ? `film v${c.version} ${anchorLabel(a)}` : "" }),
    el("span", { class: "ver", text: `v${c.version}` }),
    el("span", { class: `status st-${c.status}`, text: c.status })),
  place ? el("div", { class: "c-item" }, `part on disk ${itemLabel(place.part)}${place.gen ? ` (gen ${place.gen})` : ""}`,
    el("span", { class: "muted", text: ` · film anchor v${c.version} ${anchorLabel(a)}${a.item ? ` on ${itemLabel(a.item)}` : ""}` }))
    : a.item ? el("div", { class: "c-item" }, `${aTrackLabel || ""} ${itemLabel(a.item)}: `, el("em", { text: itemText(a.item, a.item_text) })) : null,
  rel.other && rel.sameId ? el("div", { class: "c-same" },
    el("button", {
      type: "button", class: "link", text: `same id in v${state.shown}`,
      onclick: (e) => { e.stopPropagation(); selectItem(rel.sameId.item); },
    }),
    ": ", el("em", { text: itemText(rel.sameId.item.id, rel.sameId.item.text) })) : null,
  el("div", { class: "c-text", text }),
  c.frame && c.frame.image ? el("img", {
    class: "thumb", alt: `frame of ${commentLabel(c.id)}`, loading: "lazy",
    src: `${mediaUrl(c.frame.image)}?v=${encodeURIComponent(c.updated_at || "")}`,
  }) : null,
  c.resolution ? el("div", { class: "c-res muted" },
    `${c.resolution.status} by ${c.resolution.by} in v${c.resolution.version}${c.resolution.note ? ": " + c.resolution.note : ""}`) : null,
  el("div", { class: "c-actions", onclick: (e) => e.stopPropagation() },
    el("button", { type: "button", class: "link", text: "Edit", onclick: () => openEditComment(c) }),
    ...statusActions(c.status).map((act) => el("button", {
      type: "button", class: "link", text: act.label, onclick: () => changeStatus(c, act),
    })),
    el("button", { type: "button", class: "link danger", text: "Delete", onclick: () => removeComment(c) })));
  return node;
}

/** Scrolls only the comment list so the node is visible; the page never scrolls in the wide layout (only the narrow one scrolls the page). */
function scrollListTo(node) {
  const list = $("comments");
  // last resort in a very low window: the column itself scrolls (never the page) so the list is in view
  const col = list.closest(".right");
  const gap = list.getBoundingClientRect().bottom - col.getBoundingClientRect().bottom;
  if (col.scrollHeight > col.clientHeight && gap > 0) col.scrollTop += gap;
  if (list.scrollHeight <= list.clientHeight) {
    if (window.matchMedia("(max-width: 900px)").matches) node.scrollIntoView({ block: "nearest", behavior: "smooth" });
    return;
  }
  const margin = 4;  // keeps the selected frame clear of the clip edge
  const l = list.getBoundingClientRect();
  const n = node.getBoundingClientRect();
  if (n.top < l.top + margin) list.scrollTo({ top: list.scrollTop + n.top - l.top - margin, behavior: "smooth" });
  else if (n.bottom > l.bottom - margin) {
    list.scrollTo({ top: list.scrollTop + Math.min(n.bottom - l.bottom + margin, n.top - l.top - margin), behavior: "smooth" });
  }
}

/** Loads the comment's version when another is shown, seeks to its anchor, redraws its shapes. */
async function openComment(c) {
  if (state.drawing) return;
  try {
    if (state.seg.on) {
      // a comment on a segment of the shown version opens in its piece; any other leaves segment mode
      const a = c.anchor || {};
      // a comment on a part on disk opens in that part at its time, while the parts on disk are listed
      const place = parseDiskTag(c.text).place;
      const part = place && state.seg.source === "disk" && isParts(state.seg.parts)
        ? partsAll().find((r) => r.id === place.part) : null;
      if (part) {
        if (!segRow(part.id)) { state.seg.onlyChanged = false; renderSegSource(); renderSegList(); }  // hidden by "changed only"
        state.selectedComment = c.id;
        selectSegment(part.id, place.t);
        renderComments();
        const node = document.querySelector(`#comments li[data-id="${CSS.escape(c.id)}"]`);
        if (node) scrollListTo(node);
        return;
      }
      const row = c.version === state.shown && a.item ? segRow(a.item) : null;
      if (row) {
        state.selectedComment = c.id;
        selectSegment(row.id, Math.max(anchorTime(a) - row.a, 0));
        renderComments();
        const node = document.querySelector(`#comments li[data-id="${CSS.escape(c.id)}"]`);
        if (node) scrollListTo(node);
        return;
      }
      setSegMode(false);
    }
    state.selectedComment = c.id;
    if (c.version !== state.shown && findVersion(state.review, c.version)) {
      const current = await showVersion(c.version);
      if (!current || state.selectedComment !== c.id) return;  // another click or switch came later
    }
    video.pause();
    seek(anchorTime(c.anchor));
    if (c.anchor && c.anchor.item && findItem(state.manifest, c.anchor.item)) {
      state.selectedItem = c.anchor.item;
      for (const node of document.querySelectorAll(".item")) node.classList.toggle("selected", node.dataset.id === c.anchor.item);
      renderItemInfo();
    }
    const shapes = c.frame && c.frame.shapes;
    if (shapes && shapes.length) {
      const t = c.frame && Number.isFinite(c.frame.t) ? c.frame.t : anchorTime(c.anchor);
      seek(t);
      showOverlay(shapes, video.currentTime);
    } else hideOverlay();
    renderComments();
    // bring the comment into view in the list; hidden by the filter, it stays absent
    const node = document.querySelector(`#comments li[data-id="${CSS.escape(c.id)}"]`);
    if (node) scrollListTo(node);
  } catch (err) {
    showError(err);
  }
}

async function changeStatus(c, act) {
  const d = state.noteDraft;
  const draft = d && d.id === c.id && d.status === act.status ? d.note : "";
  const note = await askNote(`${act.label}: ${commentLabel(c.id)}.`, needsNote(act.status), draft);
  if (note === null) return;
  if (needsNote(act.status) && !note) { showError("a note is required"); return; }
  // the version shown when the change is made goes with every status change
  const body = { status: act.status, version: state.shown };
  if (note) body.note = note;
  try {
    await api.updateComment(c.id, body);
    state.noteDraft = null;
    await refresh();
  } catch (err) {
    state.noteDraft = { id: c.id, status: act.status, note: note || "" };
    showError(err);
  }
}

async function removeComment(c) {
  if (!confirm(`Delete ${commentLabel(c.id)}? Its frame image is deleted too.`)) return;
  try {
    await api.deleteComment(c.id);
    if (state.form && state.form.id === c.id) { cancelDraw(); closeForm(); }
    await refresh();
  } catch (err) {
    showError(err);
  }
}

// ---------- segment mode ("Parts") ----------

/** The rows of segment mode: this version's pieces, or the parts on disk joined with them ("Disk"). */
function segRows() {
  if (!(state.seg.source === "disk" && isParts(state.seg.parts))) return segmentRows(state.manifest, state.seg.listing);
  const parts = partsAll();
  return state.seg.onlyChanged ? parts.filter((r) => r.changed) : parts;  // "changed only": the redone parts
}

/** Every part on disk, in order, joined with the shown version (the neighbours a new part's comment anchors on). */
function partsAll() {
  return partsRows(state.seg.parts, segmentRows(state.manifest, state.seg.listing));
}

function segRow(id) {
  return segRows().find((r) => r.id === id) || null;
}

function selectedSegRow() {
  return state.seg.selected ? segRow(state.seg.selected) : null;
}

/** The mode switch shows for a version whose manifest has pieces; a version without them leaves the mode. */
function syncSegMode() {
  setAuto(false);  // another version: its pieces load paused
  const offered = hasPieces(state.manifest);
  $("seg-mode").hidden = !offered;
  if (!offered) { setSegMode(false); return; }
  if (state.seg.on) {
    renderSegList();
    renderSegView();
    loadSegments();
    loadParts();
  }
}

function setSegMode(on) {
  if (on === state.seg.on || (on && (state.drawing || state.saving))) return;
  state.seg.on = on;
  document.body.classList.toggle("seg-mode", on);
  $("seg-mode").classList.toggle("on", on);
  $("seg-panel").hidden = !on;
  if (state.form) renderForm();
  if (on) {
    video.pause();
    renderSegList();
    renderSegView();
    loadSegments();
    loadParts();
  } else {
    setAuto(false);
    segVideo.pause();  // pauses the stems too; the mixer keeps its toggles for the way back
    for (const a of $("seg-takes").querySelectorAll("audio")) a.pause();  // a hidden take must not keep sounding
    tick();
    applyZoom();  // the lanes were hidden: fit them again
  }
}

$("seg-mode").addEventListener("click", () => setSegMode(!state.seg.on));

/** Loads the shown version's GET /api/segments listing: live, playable, accepted, takes. */
async function loadSegments() {
  const token = state.versionToken;
  try {
    const listing = await api.getSegments(state.shown);
    if (token !== state.versionToken) return;
    state.seg.listing = listing;
  } catch (err) {
    if (token !== state.versionToken) return;
    showError(err);
  }
  if (!state.seg.on) return;
  renderSegList();
  renderSegView();
}

function badgeNodes(row) {
  return el("span", { class: "badges" },
    ...(row.source === "disk" ? partsBadges(row, state.shown) : segmentBadges(row)).map((b) => el("span", { class: `tag b-${b.kind}`, text: b.label, title: b.title })));
}

function renderSegList() {
  if (!state.seg.on) return;
  const counts = commentedItems((state.review && state.review.comments) || [], state.shown);
  $("seg-list").replaceChildren(...segRows().map((r) => el("li", {
    class: `seg-row${r.id === state.seg.selected ? " selected" : ""}`, "data-id": r.id,
    title: itemText(r.id, r.text),
    onclick: () => pickSegment(r.id),
  },
  el("div", { class: "seg-row-head" },
    el("strong", { text: r.label }),
    el("span", { class: "anchor", text: `${formatTime(r.source === "disk" ? r.pa : r.a)} · ${r.secs.toFixed(1)} s` }),
    counts.has(r.id) ? el("span", { class: "marker", title: `${counts.get(r.id)} comment(s)`, text: counts.get(r.id) }) : null),
  r.text ? el("div", { class: "seg-row-text", text: itemText(r.id, r.text) }) : null,
  badgeNodes(r))));
}

/** A click on a list row: during play all the clicked part plays on from its start, else it waits paused. */
function pickSegment(id) {
  selectSegment(id);
  if (state.seg.auto) playWhenReady();
}

/** Selects a segment and moves its piece to piece time `t`. */
function selectSegment(id, t = 0) {
  if (state.drawing || !segRow(id)) return;
  if (state.seg.selected !== id) {
    state.seg.selected = id;
    renderSegList();
    renderSegView();
    loadSegments();  // fresh takes and slices: a redo since the last load changes <key>.wav and its split
  }
  if (!segVideo.getAttribute("src")) return;
  segVideo.pause();
  if (segVideo.readyState >= 1) segVideo.currentTime = t;
  else segVideo.addEventListener("loadedmetadata", () => { segVideo.currentTime = t; }, { once: true });
}

/** Puts the row's piece and stems in the segment player; nothing for a stand-in or a gone generation. */
function loadPiece(row) {
  const playable = row && !unplayableReason(row);
  // a parts row's paths are relative to the parts file's folder, a version's to its manifest's folder
  const base = row && row.source === "disk" ? state.seg.partsDir : manifestDir(state.review, state.shown);
  const media = playable ? pieceMedia(row, base) : { video: null, stems: [] };
  const music = media.video ? musicSource(row, state.shown) : null;  // the film's music slice
  const musicKey = music ? `${music.path}#${music.slice.a},${music.slice.b}|${music.label}` : "";
  const key = media.video && `${media.video}|${musicKey}`;  // a listing that brings the music reloads the stems
  if (key === state.seg.key) return;
  const sameVideo = media.video === state.seg.src;
  state.seg.src = media.video;
  state.seg.key = key;
  const playing = sameVideo && !segVideo.paused;
  segVideo.pause();
  segMixer.load(music ? [...media.stems, music] : media.stems);
  // the owner's mutes stay, by track, from piece to piece (play all), also across a piece without that track
  for (const s of segMixer.stems) if (state.seg.mutes[s.track]) segMixer.set(s.track, false);
  if (sameVideo) {
    // only the music changed (the listing came after the piece): the piece keeps its place
    if (playing) segVideo.play().catch(() => {});
  } else if (media.video) {
    segVideo.src = mediaUrl(media.video);
    $("seg-play").textContent = "▶";  // a new piece starts paused; its "pause" event may not come (it never played)
  }
  else { segVideo.removeAttribute("src"); segVideo.load(); }
  const box = $("seg-stem-toggles");
  box.replaceChildren(...segMixer.stems.map((s) => el("label", { class: "toggle" },
    el("input", { type: "checkbox", checked: s.on, onchange: (e) => {
      segMixer.set(s.track, e.target.checked);
      state.seg.mutes[s.track] = !e.target.checked;
    } }),
    s.label)));
  $("seg-stems").hidden = !segMixer.stems.length;
}

// The part text sits under the video, clamped to 3 lines; "more" opens it when it is longer.
function setSegText(text) {
  const el = $("seg-text"), more = $("seg-text-more");
  el.textContent = text;
  el.classList.add("clamped");
  more.textContent = "more";
  more.setAttribute("aria-expanded", "false");
  more.hidden = !(text && el.scrollHeight > el.clientHeight + 1);
}

function renderSegView() {
  const row = selectedSegRow();
  $("seg-view").hidden = !row;
  $("seg-empty").hidden = Boolean(row);
  loadPiece(row);
  if (!row) return;
  const reason = unplayableReason(row);
  $("seg-title").textContent = row.label;
  $("seg-time").textContent = row.source === "disk"
    ? `parts ${formatTime(row.pa)} – ${formatTime(row.pb)} (${row.secs.toFixed(1)} s)` + (row.inVersion ? ` · film v${state.shown} ${formatTime(row.a)}` : "")
    : `film ${formatTime(row.a)} – ${formatTime(row.b)} (${row.secs.toFixed(1)} s)`;
  $("seg-badges").replaceChildren(badgeNodes(row));
  setSegText(itemText(row.id, row.text));
  // not playable: playback and comments are off, with the reason
  $("seg-reason").hidden = !reason;
  $("seg-reason").textContent = reason ? `Playback and comments are off: ${reason}.` : "";
  $("seg-player").hidden = Boolean(reason);
  $("seg-controls").hidden = Boolean(reason);
  $("seg-comment").disabled = Boolean(reason);
  $("seg-comment").title = reason ? `No comment: ${reason}` : row.source === "disk"
    ? "Comment at this time of the part: its place (part, time, gen) leads the text (c)" : "Comment at this time of the piece (c)";
  renderSegActions(row);
  renderTakes(row);
  segTick();
}

function acceptState(row) {
  const acc = row.accepted;
  if (acc) {
    const when = acc.at ? ` at ${String(acc.at).slice(0, 16).replace("T", " ")}` : "";
    const changed = row.acceptedSame ? "" : "; the piece or a take changed since";
    return `Accepted in v${acc.version}${acc.by ? ` by ${acc.by}` : ""}${when}${acc.note ? `: ${acc.note}` : ""}${changed}.`;
  }
  if (row.standIn) return "A stand-in cannot be accepted.";
  if (row.live === null) return "Server facts not loaded.";
  if (row.playable === false) return "Not playable: rebuild before accepting.";
  if (row.live === false) return "A newer piece is on disk: assemble a new version and accept it there.";
  return "Not accepted.";
}

function renderSegActions(row) {
  const disk = row.source === "disk";
  $("seg-accept-state").parentElement.hidden = disk;  // Accept pins a version's piece: it is done in the version view
  if (disk) return;
  $("seg-accept-state").textContent = acceptState(row);
  $("seg-accept").hidden = Boolean(row.accepted && row.acceptedSame);
  $("seg-accept").textContent = row.accepted ? "Accept again" : "Accept";
  $("seg-accept").disabled = state.seg.busy || !canAccept(row);
  $("seg-undo").hidden = !row.accepted;
  $("seg-undo").disabled = state.seg.busy || !canUnaccept(row);
}

function renderTakes(row) {
  const box = $("seg-takes");
  box.hidden = !row.takes.length || Boolean(unplayableReason(row));
  if (box.hidden) { box.replaceChildren(); return; }
  box.replaceChildren(
    el("div", { class: "seg-takes-head" },
      el("strong", { text: "Takes" }),
      el("span", { class: "muted small-text", text: "listen only: A is the line's current take file (after a redo it differs from the piece, whose take is then a .prev), B an earlier one; in a oneTake segment A plays only the line's own part of the segment's one take, B the whole earlier take" })),
    ...row.takes.map((take) => takeNode(take)));
}

function takeNode(take) {
  const n = state.shown;
  const found = findItem(state.manifest, take.item);
  const slice = takeSlice(take);
  const aUrl = take.a ? takeUrl(n, take.a.name) : null;
  const missing = state.seg.listing ? "no take file" : "takes not loaded";
  const bAudio = el("audio", { controls: true, preload: "none" });
  const bInfo = el("span", { class: "take-info" });
  const bSel = el("select", { title: "The earlier take played as B" },
    ...take.b.map((f, i) => el("option", { value: i, text: takeLabel(f.name, take.key) })));
  const setB = () => {
    const f = take.b[Number(bSel.value)];
    bAudio.src = takeUrl(n, f.name) || "";
    bInfo.textContent = takeInfo(f.index);
  };
  bSel.addEventListener("change", setB);
  if (take.b.length) setB();
  return el("div", { class: "take" },
    el("div", { class: "take-head" },
      el("strong", { text: itemLabel(take.item) }),
      el("span", { text: found ? itemText(found.item.id, found.item.text) : "" })),
    el("div", { class: "take-ab" },
      el("span", { class: "ab", text: "A" }),
      aUrl ? sliceAudio(sliceUrl(aUrl, slice), slice) : el("span", { class: "muted", text: missing }),
      el("span", { class: "take-info", text: sliceInfo(take.index, slice) })),
    el("div", { class: "take-ab" },
      el("span", { class: "ab", text: "B" }),
      take.b.length ? [bSel, bAudio, bInfo] : el("span", { class: "muted", text: state.seg.listing ? "no earlier take" : missing })));
}

/**
 * An A player; for a oneTake sentence it plays only its slice of the shared take: the media fragment `#t=a,b`
 * starts it at a, a frame-by-frame check while it plays (timeupdate alone comes every ~250 ms, late enough to
 * reach the next sentence) stops it at b and puts it back at a, and a play from outside the slice starts at a.
 */
function sliceAudio(src, slice) {
  const audio = el("audio", { controls: true, preload: slice ? "metadata" : "none", src });
  if (!slice) return audio;
  audio.title = `This sentence only: ${slice.secs.toFixed(2)} s (${slice.a.toFixed(2)}–${slice.b.toFixed(2)} s of the segment's one take)`;
  // a position before the slice (a seek back while playing) goes to its start; at its end it stops and rewinds
  const keepInSlice = () => {
    if (audio.currentTime < slice.a - 0.05) audio.currentTime = slice.a;
    // the last sentence's b can sit a hair past the file's end: `ended` is its end then
    if (!pastSlice(slice, audio.currentTime, audio.ended)) return false;
    audio.pause();
    audio.currentTime = slice.a;
    return true;
  };
  const watch = () => { if (!audio.paused && !keepInSlice()) requestAnimationFrame(watch); };
  audio.addEventListener("play", () => {
    if (audio.currentTime >= slice.b) audio.currentTime = slice.a;
    keepInSlice();
    requestAnimationFrame(watch);
  });
  audio.addEventListener("seeking", keepInSlice);
  audio.addEventListener("timeupdate", keepInSlice);  // also when the tab is hidden and frames stop
  audio.addEventListener("ended", keepInSlice);
  return audio;
}

/** Back in the page (after a redo in the terminal, say): reload the takes unless one is playing. */
function refreshTakesOnReturn() {
  if (!state.seg.on || document.hidden) return;
  if ([...$("seg-takes").querySelectorAll("audio")].some((a) => !a.paused)) return;
  loadSegments();
}
window.addEventListener("focus", refreshTakesOnReturn);
document.addEventListener("visibilitychange", refreshTakesOnReturn);

// one sound at a time: a take that starts pauses the piece and the other takes, the piece pauses the takes
$("seg-takes").addEventListener("play", (e) => {
  segVideo.pause();
  for (const a of $("seg-takes").querySelectorAll("audio")) if (a !== e.target) a.pause();
}, true);
segVideo.addEventListener("play", () => {
  for (const a of $("seg-takes").querySelectorAll("audio")) a.pause();
});

async function acceptSegment() {
  const row = selectedSegRow();
  if (!canAccept(row) || state.seg.busy) return;
  const note = await askNote(`Accept ${row.label} as built in v${state.shown}.`, false);
  if (note === null) return;
  const body = { version: state.shown };
  if (note) body.note = note;
  await segAction(() => api.acceptSegment(row.id, body));
}

async function unacceptSegment() {
  const row = selectedSegRow();
  if (!canUnaccept(row) || state.seg.busy) return;
  if (!confirm(`Undo the accept of ${row.label}?`)) return;
  await segAction(() => api.unacceptSegment(row.id).catch((err) => { if (err.status !== 404) throw err; }));
}

/** Runs an accept or undo, then reloads the listing (409: the piece changed; the reload shows why). */
async function segAction(call) {
  state.seg.busy = true;
  const row = selectedSegRow();
  if (row) renderSegActions(row);
  try {
    await call();
  } catch (err) {
    showError(err);
  } finally {
    state.seg.busy = false;
  }
  await loadSegments();
}

$("seg-accept").addEventListener("click", acceptSegment);
$("seg-undo").addEventListener("click", unacceptSegment);

// the piece player
function segPlayable() {
  const row = selectedSegRow();
  return Boolean(row && !unplayableReason(row) && segVideo.getAttribute("src"));
}

function segTogglePlay() {
  if (!segPlayable()) return;
  if (segVideo.paused || segVideo.ended) {
    segVideo.play().catch((err) => { if (err.name !== "AbortError") showError(err); });
  } else segVideo.pause();
}

function segFrameMove(dir) {
  if (!segPlayable()) return;
  segVideo.pause();
  segVideo.currentTime = clampTime(segVideo.currentTime + dir * step(), segVideo.duration);
}

function segTick() {
  const row = selectedSegRow();
  if (!row) return;
  const t = segVideo.currentTime || 0;
  const d = Number.isFinite(segVideo.duration) && segVideo.duration > 0 ? segVideo.duration : row.secs;
  $("seg-clock").textContent = row.source === "disk"
    ? `${formatTime(t)} / ${formatTime(d)} · parts ${formatTime(Math.min(row.pa + t, row.pb))}`
    : `${formatTime(t)} / ${formatTime(d)} · film ${formatTime(pieceToFilm(row, t))}`;
  if (document.activeElement !== $("seg-scrub")) $("seg-scrub").value = d ? Math.round((t / d) * 1000) : 0;
}

/**
 * A comment at the piece's time: an ordinary comment on the segment item, at film time a + t; on a part on disk
 * the text also carries the part's real place (diskAnchor / withDiskTag), also for a part not in the version.
 */
function openPieceComment() {
  const row = selectedSegRow();
  if (!row || !segPlayable() || !(row.item || row.source === "disk")) return;
  segVideo.pause();
  openNewComment({ kind: "piece", track: row.track, item: row.item, t: segVideo.currentTime || 0, row });
}

$("seg-play").addEventListener("click", segTogglePlay);
$("seg-comment").addEventListener("click", openPieceComment);
$("seg-scrub").addEventListener("input", (e) => {
  if (!segPlayable()) return;
  const d = Number.isFinite(segVideo.duration) ? segVideo.duration : 0;
  segVideo.currentTime = (Number(e.target.value) / 1000) * d;
});
segVideo.addEventListener("click", segTogglePlay);
segVideo.addEventListener("play", () => { $("seg-play").textContent = "❚❚"; });
segVideo.addEventListener("pause", () => { $("seg-play").textContent = "▶"; segTick(); });
for (const ev of ["timeupdate", "seeked", "loadedmetadata"]) segVideo.addEventListener(ev, segTick);
segVideo.addEventListener("error", () => {
  if (!segVideo.error || !segVideo.getAttribute("src")) return;
  $("seg-reason").textContent = `This browser cannot play the piece ${state.seg.src} (media error ${segVideo.error.code}${segVideo.error.message ? ": " + segVideo.error.message : ""}).`;
  $("seg-reason").hidden = false;
});

// the parts on disk ("Disk") and play all
/** Fetches the current version's <video>.parts.json; none (404) hides the "Disk" switch. */
async function loadParts() {
  const path = partsPath(versionVideo(state.review, state.review && state.review.current_version, null));
  let doc = null;
  if (path) {
    try {
      const r = await fetch(mediaUrl(path), { cache: "no-store" });
      if (r.ok) doc = await r.json();
    } catch (err) { doc = null; }
  }
  state.seg.parts = isParts(doc) ? doc : null;
  // the parts on disk are what the owner works on: they are the default source until another is picked
  if (state.seg.parts && !state.seg.picked) state.seg.source = "disk";
  state.seg.partsDir = path && path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "";
  if (!state.seg.parts && state.seg.source === "disk") state.seg.source = "version";
  renderSegSource();
  if (state.seg.on) { renderSegList(); renderSegView(); }
}

function renderSegSource() {
  const disk = state.seg.source === "disk";
  $("seg-source").hidden = !state.seg.parts;
  $("seg-source").classList.toggle("on", disk);
  $("seg-source").textContent = disk ? "Disk ✓" : "Disk";
  $("seg-only-wrap").hidden = !disk;
  $("seg-only").checked = state.seg.onlyChanged;
  $("seg-all").textContent = state.seg.auto ? "■ Stop" : "▶ All";
  $("seg-all").classList.toggle("on", state.seg.auto);
  const p = state.seg.parts;
  $("seg-src-note").textContent = disk && p
    ? `the current parts on disk (${p.segments.length}, ${formatTime(p.total || 0)}, made ${String(p.made || "").slice(0, 16).replace("T", " ")} UTC)`
    : `the pieces of v${state.shown}`;
}

function setAuto(on) {
  state.seg.auto = on;
  renderSegSource();
}

/** Play all: starts the selected piece as soon as it can play (a fresh src needs its data first). A wait that
 * outlives its piece (another segment, play all stopped) does nothing. */
function playWhenReady() {
  if (!segPlayable()) return;
  const src = state.seg.src;
  const go = () => {
    if (!state.seg.auto || state.seg.src !== src) return;
    segVideo.play().catch((err) => { if (err.name !== "AbortError") showError(err); });
  };
  if (segVideo.readyState >= 2) go();
  else segVideo.addEventListener("canplay", go, { once: true });
}

$("seg-source").addEventListener("click", async () => {
  if (!state.seg.parts) return;
  setAuto(false);  // the other source loads another piece, paused
  segVideo.pause();
  state.seg.picked = true;
  const keep = state.seg.selected;
  state.seg.source = state.seg.source === "disk" ? "version" : "disk";
  if (state.seg.source === "disk") await loadParts();  // fresh: a piece rebuilt since the last load
  if (keep && !segRow(keep)) state.seg.selected = null;
  renderSegSource();
  renderSegList();
  renderSegView();
});

$("seg-only").addEventListener("change", (e) => {
  state.seg.onlyChanged = e.target.checked;
  if (state.seg.selected && !segRow(state.seg.selected)) { setAuto(false); segVideo.pause(); state.seg.selected = null; }
  renderSegList();
  renderSegView();
});

// A narrower window can make the text longer than 3 lines (or a wider one shorter): decide "more" again.
window.addEventListener("resize", () => {
  const el = $("seg-text"), more = $("seg-text-more");
  if (el.classList.contains("clamped")) more.hidden = !(el.textContent && el.scrollHeight > el.clientHeight + 1);
});
$("seg-text-more").addEventListener("click", () => {
  const el = $("seg-text"), more = $("seg-text-more");
  const open = el.classList.toggle("clamped") === false;
  more.textContent = open ? "less" : "more";
  more.setAttribute("aria-expanded", String(open));
});
$("seg-all").addEventListener("click", () => {
  if (state.seg.auto) { setAuto(false); segVideo.pause(); return; }
  const rows = segRows();
  const sel = selectedSegRow();
  const start = sel && !sel.standIn && sel.playable !== false ? sel : nextPlayable(rows, null);
  if (!start) return;
  setAuto(true);
  if (start.id !== state.seg.selected) selectSegment(start.id, 0);
  else if (segVideo.ended) segVideo.currentTime = 0;
  playWhenReady();
});

// play all: the next playable segment when a piece ends; the last one stops it
segVideo.addEventListener("ended", () => {
  if (!state.seg.auto || !state.seg.on) return;
  const next = nextPlayable(segRows(), state.seg.selected);
  if (!next) { setAuto(false); return; }
  selectSegment(next.id, 0);
  playWhenReady();
  const li = $("seg-list").querySelector(`[data-id="${CSS.escape(next.id)}"]`);
  if (li) li.scrollIntoView({ block: "nearest" });
});

// ---------- keyboard ----------

$("help-btn").addEventListener("click", () => $("help-dialog").showModal());

function onKey(e) {
  if (document.querySelector("dialog[open]")) return;
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) && e.target.type !== "checkbox" && e.target.type !== "range";
  if (e.key === "Escape") {
    if (state.drawing) cancelDraw();
    else if (state.form) closeForm();
    else hideOverlay();
    if (typing) e.target.blur();
    e.preventDefault();
    return;
  }
  if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === "?") { $("help-dialog").showModal(); e.preventDefault(); return; }  // the keyboard list, as the "?" button (both modes)
  if (e.key === " " && e.target.type === "checkbox") return;  // Space ticks a focused checkbox, not play
  if (state.seg.on) {
    switch (e.key) {
      case " ": segTogglePlay(); break;
      case ",": segFrameMove(-1); break;
      case ".": segFrameMove(1); break;
      case "c": openPieceComment(); break;
      default: return;
    }
    e.preventDefault();
    return;
  }
  switch (e.key) {
    case " ": togglePlay(); break;
    case ",": frameMove(-1); break;
    case ".": frameMove(1); break;
    case "c": openNewComment({ kind: "point" }); break;
    case "d": startDraw(); break;
    case "i": setRange("in"); break;
    case "o": setRange("out"); break;
    case "+": case "=": zoomBy(ZOOM_STEP); break;
    case "-": zoomBy(1 / ZOOM_STEP); break;
    case "0": zoomTo(Infinity); break;
    case "p": if (!$("popout-btn").hidden) togglePopout(); break;
    default: return;
  }
  e.preventDefault();
}

document.addEventListener("keydown", onKey);

init();
