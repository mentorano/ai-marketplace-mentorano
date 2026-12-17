// Tests for lib.js, the pure logic of the video-review page.  Run: node --test lib.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import * as lib from "./lib.js";

const manifest = {
  format: "narrated-video-manifest", version: 1, skill: "pitch-video", video: "pitch.mp4",
  duration: 20, width: 1920, height: 1080, fps: 25, draft: true,
  tracks: [
    { id: "segments", kind: "chapter", label: "Segments", timing: "exact", items: [
      { id: "seg-0", a: 0, b: 10, text: "Intro", ref: { file: "pitch.json", path: "segments[0]" } },
      { id: "seg-1", a: 10, b: 20, text: "Demo", ref: { file: "pitch.json", path: "segments[1]" } },
    ] },
    { id: "narration", kind: "narration", label: "Narration", timing: "exact", items: [
      { id: "seg-0.s0", a: 1, b: 4, text: "Hello", ref: { file: "pitch.json", path: "segments[0].say[0]" } },
      { id: "seg-0.s2", a: 5, b: 8, text: "Second", say: "Sekond", ref: { file: "pitch.json", path: "segments[0].say[2]" } },
      { id: "seg-1.s0", a: 11, b: 15, text: "Third", say: "Third", ref: { file: "pitch.json", path: "segments[1].say[0]" } },
    ] },
    { id: "captions", kind: "caption", label: "Captions", timing: "estimated", items: [
      { id: "seg-0.c0", a: 1, b: 6, text: "A", ref: { file: "pitch.json", path: "segments[0].caps[0]" } },
      { id: "seg-0.n0", a: 3, b: 7, text: "B", ref: { file: "pitch.json", path: "segments[0].notes[0]" } },
      { id: "seg-0.c1", a: 6, b: 9, text: "C", ref: { file: "pitch.json", path: "segments[0].caps[1]" } },
    ] },
    { id: "empty", kind: "music", label: "Empty", timing: "exact", items: [] },
  ],
  stems: [
    { track: "narration", path: "pitch.voice.wav" },
    { track: "source", path: "pitch.source.wav" },
    { track: "music", path: "pitch.music.wav" },
  ],
};

test("frameStep: manifest fps, then media fps, then 1/30 s", () => {
  assert.equal(lib.frameStep(manifest, { fps: 60 }), 1 / 25);
  assert.equal(lib.frameStep(null, { fps: 60 }), 1 / 60);
  assert.equal(lib.frameStep({ fps: 0 }, null), 1 / 30);
  assert.equal(lib.frameStep(null, null), 1 / 30);
});

test("formatTime and clampTime", () => {
  assert.equal(lib.formatTime(83.4567), "1:23.457");
  assert.equal(lib.formatTime(0), "0:00.000");
  assert.equal(lib.formatTime(3725.5), "1:02:05.500");
  assert.equal(lib.clampTime(-1, 10), 0);
  assert.equal(lib.clampTime(12, 10), 10);
  assert.equal(lib.clampTime(5, NaN), 5);
});

test("joinPath folds . and .. segments; mediaUrl encodes each segment", () => {
  assert.equal(lib.joinPath("pitch.review/versions/v1", "pitch.voice.wav"), "pitch.review/versions/v1/pitch.voice.wav");
  assert.equal(lib.joinPath("final", "../beats.json"), "beats.json");
  assert.equal(lib.joinPath("", "./a/b.mp4"), "a/b.mp4");
  assert.equal(lib.joinPath("a", "../../x"), "../x");
  assert.equal(lib.mediaUrl("my dir/a#1.mp4"), "/media/my%20dir/a%231.mp4");
  assert.equal(lib.dirname("a/b/c.json"), "a/b");
  assert.equal(lib.dirname("c.json"), "");
});

test("versionVideo and manifestDir resolve from the review folder", () => {
  const review = {
    subject: { type: "skill", manifest: "pitch.manifest.json" },
    versions: [
      { n: 1, video: "pitch.review/versions/v1/pitch.mp4", manifest: "pitch.review/versions/v1/pitch.manifest.json" },
      { n: 2, video: "pitch.mp4", manifest: "pitch.manifest.json" },
    ],
  };
  assert.equal(lib.versionVideo(review, 1), "pitch.review/versions/v1/pitch.mp4");
  assert.equal(lib.manifestDir(review, 1), "pitch.review/versions/v1");
  assert.equal(lib.manifestDir(review, 2), "");
  const ext = { subject: { type: "external", video: "clip.webm" }, versions: [] };
  assert.equal(lib.versionVideo(ext, 1, null), "clip.webm");
});

test("stemSources: labels by kind, paths from the manifest folder; none without stems", () => {
  const s = lib.stemSources(manifest, "pitch.review/versions/v1");
  assert.deepEqual(s.map((x) => x.label), ["Voice", "App sound", "Music"]);
  assert.equal(s[0].path, "pitch.review/versions/v1/pitch.voice.wav");
  assert.deepEqual(lib.stemSources({ ...manifest, stems: [] }, ""), []);
  assert.deepEqual(lib.stemSources({ tracks: [] }, ""), []);
});

test("stem mode and drift", () => {
  assert.equal(lib.allStemsOn({ narration: true, music: true }), true);
  assert.equal(lib.allStemsOn({ narration: true, music: false }), false);
  assert.equal(lib.needsResync(10, 10.1), false);
  assert.equal(lib.needsResync(10, 10.2), true);
});

test("ffmpegCommand makes an H.264/AAC MP4 copy", () => {
  assert.equal(lib.ffmpegCommand("clips/screen.mov"),
    'ffmpeg -i "screen.mov" -c:v libx264 -pix_fmt yuv420p -c:a aac -movflags +faststart "screen.mp4"');
  assert.match(lib.ffmpegCommand("a.mp4"), /"a-h264\.mp4"$/);
  assert.match(lib.ffmpegCommand('we"ird$.mkv'), /-i "we\\"ird\\\$\.mkv"/);
});

test("laneLayout: % placement, empty tracks left out, overlaps stacked, estimated flag", () => {
  const lanes = lib.laneLayout(manifest, 20);
  assert.deepEqual(lanes.map((l) => l.track.id), ["segments", "narration", "captions"]);
  const seg = lanes[0];
  assert.equal(seg.rows, 1);
  assert.equal(seg.items[1].left, 50);
  assert.equal(seg.items[1].width, 50);
  const caps = lanes[2];
  assert.equal(caps.estimated, true);
  assert.equal(caps.rows, 2);
  assert.deepEqual(caps.items.map((x) => [x.item.id, x.row]), [["seg-0.c0", 0], ["seg-0.n0", 1], ["seg-0.c1", 0]]);
  assert.deepEqual(lib.laneLayout(null, 20), []);
  assert.equal(lib.laneLayout(manifest, 0).length, 3, "falls back to the manifest duration");
});

test("lanes zoom: the window clamps to [MIN_VIEW_SECS, duration], the factor follows it", () => {
  assert.equal(lib.clampView(60, 516), 60);
  assert.equal(lib.clampView(1, 516), lib.MIN_VIEW_SECS);
  assert.equal(lib.clampView(900, 516), 516);
  assert.equal(lib.clampView(NaN, 516), 516, "no window yet: the whole video");
  assert.equal(lib.clampView(1, 3), 3, "a video shorter than the minimum shows whole");
  assert.equal(lib.zoomFactor(60, 600), 10);
  assert.equal(lib.zoomFactor(900, 600), 1);
  assert.equal(lib.zoomFactor(60, 0), 1);
});

test("lanes zoom: a Ctrl+wheel event zooms in proportion to its deltaY", () => {
  const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} != ${b}`);
  near(lib.wheelZoomFactor(-100), lib.ZOOM_STEP);           // a Chrome mouse notch up: one step in
  near(lib.wheelZoomFactor(100), 1 / lib.ZOOM_STEP);        // down: one step out
  near(lib.wheelZoomFactor(-3, 1), lib.ZOOM_STEP);          // a Firefox notch, in lines
  near(lib.wheelZoomFactor(-1, 2), lib.ZOOM_STEP);          // a page is capped at one step
  near(lib.wheelZoomFactor(-1000), lib.ZOOM_STEP);          // a big delta: at most one step per event
  assert.equal(lib.wheelZoomFactor(0), 1);
  assert.equal(lib.wheelZoomFactor(NaN), 1);
  const pinch = lib.wheelZoomFactor(-2);                    // a trackpad pinch sends many small events
  assert.ok(pinch > 1 && pinch < 1.02, `pinch event zooms by ${pinch}`);
  // ten pinch events of 10 px add up to one notch, not ten steps (the old fixed x1.6 per event)
  let f = 1;
  for (let i = 0; i < 10; i++) f *= lib.wheelZoomFactor(-10);
  near(f, lib.ZOOM_STEP);
});

test("lanes zoom: the remembered view never is a clip's own length", () => {
  assert.equal(lib.viewToStore(12.5, 20), 12.5);
  assert.equal(lib.viewToStore(20, 20), Infinity, "zoomed out to the whole clip: remember 'whole', not 20 s");
  assert.equal(lib.viewToStore(32, 20), Infinity);
  assert.equal(lib.viewToStore(Infinity, 20), Infinity, "Fit");
  assert.equal(lib.viewToStore(1, 516), lib.MIN_VIEW_SECS);
  assert.equal(lib.viewToStore(60, 0), Infinity, "no duration yet");
  assert.equal(lib.viewToStore(3 / 1.6, 3), Infinity, "a 3 s clip zoomed in is still whole: not stored as 3 s");
  assert.equal(lib.viewToStore(5 / 1.6, 5), Infinity, "an exactly 5 s clip zoomed in is still whole");
  assert.equal(lib.viewToStore(6 / 1.6, 6), lib.MIN_VIEW_SECS, "a 6 s clip zooms in to the 5 s minimum");
  // "whole" round-trips through localStorage and opens the next, long video whole
  assert.equal(lib.clampView(Number(String(lib.viewToStore(20, 20))), 516), 516);
});

test("lanes follow the playhead only while playing or after it moved", () => {
  assert.equal(lib.followsPlayhead(true, 5, 5), true, "playing");
  assert.equal(lib.followsPlayhead(false, 5, 5), false, "a re-render while paused keeps the scroll");
  assert.equal(lib.followsPlayhead(false, 6, 5), true, "a seek while paused");
  assert.equal(lib.followsPlayhead(false, 0, undefined), true, "the first render");
});

test("item under the playhead", () => {
  assert.equal(lib.itemAt(manifest.tracks[0].items, 10).id, "seg-1");
  assert.equal(lib.itemAt(manifest.tracks[1].items, 4.5), null);
  assert.equal(lib.itemAt(manifest.tracks[2].items, 6.5).id, "seg-0.c1", "latest start wins");
  assert.deepEqual(lib.activeItems(manifest, 3.5), { segments: "seg-0", narration: "seg-0.s0", captions: "seg-0.n0" });
});

test("narrationAt: current and next line", () => {
  let n = lib.narrationAt(manifest, 2);
  assert.equal(n.current.id, "seg-0.s0");
  assert.equal(n.next.id, "seg-0.s2");
  n = lib.narrationAt(manifest, 4.5);
  assert.equal(n.current, null);
  assert.equal(n.next.id, "seg-0.s2");
  n = lib.narrationAt(manifest, 12);
  assert.equal(n.current.id, "seg-1.s0");
  assert.equal(n.next, null);
  assert.deepEqual(lib.narrationAt(null, 1), { current: null, next: null });
});

test("sayDiffers", () => {
  assert.equal(lib.sayDiffers(manifest.tracks[1].items[1]), true);
  assert.equal(lib.sayDiffers(manifest.tracks[1].items[2]), false);
  assert.equal(lib.sayDiffers(manifest.tracks[1].items[0]), false);
});

test("buildAnchor: point, range (swapped, equal ends → point at that end), item", () => {
  assert.deepEqual(lib.buildAnchor({ kind: "point", t: 1.23456 }), { t: 1.235 });
  assert.deepEqual(lib.buildAnchor({ kind: "range", a: 5, b: 2 }), { a: 2, b: 5 });
  assert.deepEqual(lib.buildAnchor({ kind: "range", a: 3, b: 3, t: 4 }), { t: 3 });
  assert.deepEqual(lib.buildAnchor({ kind: "range", a: 3, b: null, t: 4 }), { t: 4 });
  const item = manifest.tracks[1].items[1];
  assert.deepEqual(lib.buildAnchor({ kind: "item", track: "narration", item }),
    { a: 5, b: 8, track: "narration", item: "seg-0.s2" });
  assert.equal(lib.anchorLabel({ a: 2, b: 5 }), "0:02.000 – 0:05.000");
  assert.equal(lib.anchorLabel({ t: 61, a: null, b: null }), "1:01.000");
  assert.equal(lib.anchorTime({ t: null, a: 7, b: 9 }), 7);
});

test("commentLabel: any id shows as stored", () => {
  assert.equal(lib.commentLabel("c15"), "c15");
  assert.equal(lib.commentLabel("c1"), "c1");
  assert.equal(lib.commentLabel("c15b"), "c15b");
  assert.equal(lib.commentLabel("cx"), "cx");
  assert.equal(lib.commentLabel(""), "");
  assert.equal(lib.commentLabel(undefined), "");
});

test("itemLabel: a numbered segment id (c<digit>…, seg-<digit>…) shows with p; others unchanged", () => {
  assert.equal(lib.itemLabel("c03"), "p03");
  assert.equal(lib.itemLabel("c01a"), "p01a");
  assert.equal(lib.itemLabel("c03.v1"), "p03.v1");
  assert.equal(lib.itemLabel("seg-0"), "p0");
  assert.equal(lib.itemLabel("seg-0.s2"), "p0.s2");
  assert.equal(lib.itemLabel("intro"), "intro");
  assert.equal(lib.itemLabel("cta"), "cta");
  assert.equal(lib.itemLabel("music"), "music");
  assert.equal(lib.itemLabel(undefined), "");
});

test("itemText: a leading own id in the text shows as the item label; anything else unchanged", () => {
  assert.equal(lib.itemText("c03", "c03 · picture+audio — intro"), "p03 · picture+audio — intro");
  assert.equal(lib.itemText("c03", "c03"), "p03");
  assert.equal(lib.itemText("c03", "c03: intro"), "p03: intro");
  assert.equal(lib.itemText("c03.v1", "c03.v1 voice"), "p03.v1 voice");
  assert.equal(lib.itemText("c03", "c03b x"), "c03b x");
  assert.equal(lib.itemText("c03", "c03_x"), "c03_x");
  assert.equal(lib.itemText("c03", "see c03 here"), "see c03 here");
  assert.equal(lib.itemText("intro", "intro text"), "intro text");
  assert.equal(lib.itemText("c03", "Hello"), "Hello");
  assert.equal(lib.itemText("c03", ""), "");
  assert.equal(lib.itemText("c03", null), "");
  assert.equal(lib.itemText("c03", undefined), "");
  assert.equal(lib.itemText("", "x"), "x");
});

test("trackLabel: a chapter track shows as Parts; others keep label, then id; null gives empty", () => {
  assert.equal(lib.trackLabel({ id: "chapters", kind: "chapter", label: "Segments" }), "Parts");
  assert.equal(lib.trackLabel({ id: "chapters", kind: "chapter" }), "Parts");
  assert.equal(lib.trackLabel({ id: "narr", kind: "narration", label: "Voice" }), "Voice");
  assert.equal(lib.trackLabel({ id: "narr", kind: "narration" }), "narr");
  assert.equal(lib.trackLabel(null), "");
  assert.equal(lib.trackLabel(undefined), "");
});

const comments = [
  { id: "c10", version: 2, status: "open", anchor: { t: 3 } },
  { id: "c2", version: 1, status: "addressed", anchor: { t: null, a: 5, b: 6, item: "seg-0.s2" } },
  { id: "c3", version: 1, status: "open", anchor: { t: 3 } },
  { id: "c4", version: 1, status: "closed", anchor: { t: 1, item: "gone" } },
  { id: "c5", version: 2, status: "wontfix", anchor: { t: 9, item: "seg-0.s2" } },
];

test("sortComments by time then id number; filterComments by status and version", () => {
  assert.deepEqual(lib.sortComments(comments).map((c) => c.id), ["c4", "c3", "c10", "c2", "c5"]);
  assert.deepEqual(lib.filterComments(comments, { status: "open", version: "all" }).map((c) => c.id), ["c10", "c3"]);
  assert.deepEqual(lib.filterComments(comments, { status: "all", version: "1", showClosed: true }).map((c) => c.id), ["c2", "c3", "c4"]);
  assert.equal(lib.filterComments(comments, { showClosed: true }).length, 5);
});

test("filterComments: closed comments hidden unless shown or picked by status; stale ones hidden on ask", () => {
  const ids = (f, shown) => lib.filterComments(comments, f, shown).map((c) => c.id);
  assert.deepEqual(ids({}), ["c10", "c2", "c3"]);                                  // closed and won't fix left out
  assert.deepEqual(ids({ showClosed: true }), ["c10", "c2", "c3", "c4", "c5"]);
  assert.deepEqual(ids({ status: "closed" }), ["c4"]);                             // picked by name: shown
  assert.deepEqual(ids({ status: "wontfix" }), ["c5"]);
  assert.deepEqual(ids({ hideStale: true }, 2), ["c10"]);                          // v1 comments are stale on v2
  assert.deepEqual(ids({ hideStale: true, showClosed: true }, 2), ["c10", "c5"]);
  assert.deepEqual(ids({ hideStale: true }, 1), ["c10", "c2", "c3"]);              // a newer comment is not stale
  assert.deepEqual(ids({ hideStale: true }), ["c10", "c2", "c3"]);                 // no version shown: nothing is stale
  assert.equal(lib.isClosed({ status: "addressed" }), false);
});

test("status actions and required notes", () => {
  assert.deepEqual(lib.statusActions("open").map((a) => a.status), ["closed", "wontfix"]);
  assert.deepEqual(lib.statusActions("addressed").map((a) => a.status), ["closed", "open", "wontfix"]);
  assert.deepEqual(lib.statusActions("closed").map((a) => a.status), ["open"]);
  assert.equal(lib.needsNote("wontfix"), true);
  assert.equal(lib.needsNote("addressed"), true);
  assert.equal(lib.needsNote("closed"), false);
  assert.equal(lib.needsNote("open"), false);
});

test("crossVersion: same version, other version with and without the same id", () => {
  assert.deepEqual(lib.crossVersion(comments[0], 2, manifest), { other: false });
  const same = lib.crossVersion(comments[1], 2, manifest);
  assert.equal(same.other, true);
  assert.equal(same.version, 1);
  assert.equal(same.sameId.item.text, "Second");
  assert.equal(same.sameId.track.id, "narration");
  assert.equal(lib.crossVersion(comments[3], 2, manifest).sameId, null);
  assert.equal(lib.crossVersion(comments[2], 2, manifest).sameId, null, "no item anchor");
  assert.equal(lib.crossVersion(comments[1], 2, null).sameId, null, "external: no manifest");
});

test("commentedItems counts only the shown version", () => {
  assert.deepEqual([...lib.commentedItems(comments, 2)], [["seg-0.s2", 1]]);
  assert.deepEqual([...lib.commentedItems(comments, 1)], [["seg-0.s2", 1], ["gone", 1]]);
});

test("contentRect: letterbox and pillarbox", () => {
  const near = (r) => Object.fromEntries(Object.entries(r).map(([k, v]) => [k, Math.round(v * 1000) / 1000 + 0]));  // + 0 folds -0
  assert.deepEqual(near(lib.contentRect(1000, 1000, 1920, 1080)), { x: 0, y: 218.75, w: 1000, h: 562.5 });
  const pillar = near(lib.contentRect(1000, 400, 1600, 900));
  assert.equal(pillar.y, 0);
  assert.equal(pillar.h, 400);
  assert.ok(pillar.x > 0);
  assert.deepEqual(lib.contentRect(0, 0, 0, 0), { x: 0, y: 0, w: 0, h: 0 });
});

test("shapes: normalize, clamp, round-trip, labels kept", () => {
  const rect = lib.rectFromPoints({ x: 300, y: 200 }, { x: 100, y: 50 });
  assert.deepEqual(rect, { type: "rect", x: 100, y: 50, w: 200, h: 150 });
  assert.deepEqual(lib.normalizeShape({ ...rect, label: "logo" }, 1000, 500),
    { type: "rect", x: 0.1, y: 0.1, w: 0.2, h: 0.3, label: "logo" });
  assert.deepEqual(lib.normalizeShape({ type: "rect", x: 900, y: -10, w: 300, h: 100 }, 1000, 500),
    { type: "rect", x: 0.9, y: 0, w: 0.1, h: 0.2 });
  const arrow = lib.normalizeShape({ type: "arrow", x1: 0, y1: 0, x2: 500, y2: 250 }, 1000, 500);
  assert.deepEqual(arrow, { type: "arrow", x1: 0, y1: 0, x2: 0.5, y2: 0.5 });
  const path = lib.normalizeShape({ type: "path", points: [[10, 10], [1200, 20]] }, 1000, 100);
  assert.deepEqual(path, { type: "path", points: [[0.01, 0.1], [1, 0.2]] });
  assert.deepEqual(lib.denormalizeShape(arrow, 1920, 1080), { type: "arrow", x1: 0, y1: 0, x2: 960, y2: 540 });
  assert.deepEqual(lib.denormalizeShape(path, 100, 10).points, [[1, 1], [100, 2]]);
});

test("isTinyShape, arrowHead, labelPoint", () => {
  assert.equal(lib.isTinyShape({ type: "rect", x: 0, y: 0, w: 2, h: 3 }), true);
  assert.equal(lib.isTinyShape({ type: "rect", x: 0, y: 0, w: 2, h: 30 }), false);
  assert.equal(lib.isTinyShape({ type: "arrow", x1: 0, y1: 0, x2: 1, y2: 1 }), true);
  assert.equal(lib.isTinyShape({ type: "path", points: [[0, 0]] }), true);
  const [p, q] = lib.arrowHead(0, 0, 10, 0, 5);
  assert.ok(p[0] < 10 && q[0] < 10 && p[1] * q[1] < 0);
  assert.deepEqual(lib.labelPoint({ type: "arrow", x1: 3, y1: 4, x2: 9, y2: 9 }), { x: 3, y: 4 });
  assert.deepEqual(lib.labelPoint({ type: "path", points: [[5, 6]] }), { x: 5, y: 6 });
});

// ---------- segment mode ----------

const K1 = "9f1c0a0b1c2d3e4f";
const K0 = "4ab0e1aa00bb11cc";
const pieced = {
  ...manifest,
  tts: "../tts",
  tracks: [
    { id: "segments", kind: "chapter", label: "Segments", timing: "exact", items: [
      { id: "demo", a: 10, b: 20, text: "Demo", piece: {
        mode: "draft", gen: "5d1e000000000000", path: "story_pieces/demo/draft/5d1e000000000000/piece.mov",
        stems: { narration: "story_pieces/demo/draft/5d1e000000000000/voice.wav",
                 source: "story_pieces/demo/draft/5d1e000000000000/source.wav" },
        keys: { take: "3c9a0b1d2e3f4a5b", picture: "b2e0000000000000", mix: "71d4000000000000" },
        takes: [{ item: "demo.s0", key: K1, sha1: "e".repeat(40) }], standIn: false } },
      { id: "intro", a: 0, b: 10, text: "Intro", piece: { standIn: true } },
      { id: "plain", a: 20, b: 25, text: "No piece" },
    ] },
    manifest.tracks[1],
  ],
};
const listing = {
  version: 4,
  segments: [
    { id: "demo", live: true, playable: true, acceptedSame: true,
      accepted: { version: 3, gen: "5d1e000000000000" },
      disk: { gen: "5d1e000000000000", keys: {}, built_at: "2026-10-29T10:00:00Z" },
      takes: [{ item: "demo.s0", key: K1, a: { name: `${K1}.wav`, size: 10, mtime: 1 },
                b: [{ name: `${K1}.prev.wav`, size: 9, mtime: 0 }, `${K0}.wav`, { name: "../evil.wav" }],
                index: { key: K1, text: "Hello", voice: "Kore", seed: 7, secs: 3.456 } }],
      index: { [K0]: { key: K0, text: "Hullo", voice: "Puck", seed: null, secs: 2 } } },
    { id: "intro", live: true, playable: true, accepted: null, acceptedSame: false, takes: [] },
  ],
};

test("hasPieces: only a chapter item with a piece object turns segment mode on", () => {
  assert.equal(lib.hasPieces(pieced), true);
  assert.equal(lib.hasPieces(manifest), false);
  assert.equal(lib.hasPieces(null), false);
  assert.equal(lib.hasPieces({ tracks: [{ id: "n", kind: "narration", items: [{ id: "x", a: 0, b: 1, piece: {} }] }] }), false);
});

test("segmentRows: chapter items with a piece, film order, joined with the listing by id", () => {
  const rows = lib.segmentRows(pieced, listing);
  assert.deepEqual(rows.map((r) => r.id), ["intro", "demo"]);
  const [intro, demo] = rows;
  assert.equal(intro.standIn, true);
  assert.equal(intro.playable, false);
  assert.deepEqual(intro.takes, []);
  assert.equal(demo.secs, 10);
  assert.equal(demo.track, "segments");
  assert.equal(demo.live, true);
  assert.equal(demo.playable, true);
  assert.equal(demo.takes.length, 1);
  const take = demo.takes[0];
  assert.equal(take.a.name, `${K1}.wav`);
  assert.deepEqual(take.b.map((f) => f.name), [`${K1}.prev.wav`, `${K0}.wav`]);  // a refused name is dropped
  assert.equal(take.b[1].index.voice, "Puck");  // an earlier key's index line, from the segment's index map
  assert.equal(take.index.seed, 7);
  // a bare array works too; before the listing loads, server facts are null
  assert.equal(lib.segmentRows(pieced, listing.segments)[1].live, true);
  const unknown = lib.segmentRows(pieced, null)[1];
  assert.equal(unknown.live, null);
  assert.equal(unknown.playable, null);
  assert.equal(unknown.takes[0].a, null);
  assert.deepEqual(lib.segmentRows(manifest, listing), []);
});

test("segmentBadges: newer piece on disk, accepted, accepted changed, stand-in, not playable", () => {
  const row = (o) => ({ standIn: false, playable: true, live: true, accepted: null, acceptedSame: null, ...o });
  const labels = (r) => lib.segmentBadges(r).map((b) => b.label);
  assert.deepEqual(labels(row({})), []);
  assert.deepEqual(labels(row({ live: false })), ["newer piece on disk"]);
  assert.deepEqual(labels(row({ accepted: { version: 4 }, acceptedSame: true })), ["accepted v4"]);
  assert.deepEqual(labels(row({ accepted: { version: 4 }, acceptedSame: false })), ["accepted v4, changed"]);
  assert.deepEqual(labels(row({ standIn: true, playable: false })), ["stand-in"]);
  assert.deepEqual(labels(row({ playable: false, live: false })), ["not playable", "newer piece on disk"]);
  assert.deepEqual(labels(row({ live: null, playable: null })), []);  // listing not loaded: no claim
});

test("segmentBadges: changed since the previous version, accepted or not", () => {
  const row = (o) => ({ standIn: false, playable: true, live: true, accepted: null, acceptedSame: null, since: null, ...o });
  const badges = (r) => lib.segmentBadges(r).map((b) => [b.label, b.title]);
  const changed = { version: 2, status: "changed", stages: ["take", "picture", "mix"] };
  // changed and not accepted: a badge whose title names the stages the way review.py diff does
  assert.deepEqual(badges(row({ since: changed })), [["changed since v2", "v2 → this version: changed: take, picture, mix"]]);
  assert.deepEqual(badges(row({ since: { version: 2, status: "stand-in → piece", stages: [] } })),
    [["changed since v2", "v2 → this version: stand-in → piece"]]);
  assert.deepEqual(badges(row({ standIn: true, playable: false, since: { version: 2, status: "piece → stand-in", stages: [] } })),
    [["stand-in", undefined], ["changed since v2", "v2 → this version: piece → stand-in"]]);
  assert.deepEqual(badges(row({ since: { version: 2, status: "added", stages: [] } })), [["new since v2", "not in v2"]]);
  // unchanged, nothing to compare with, or not loaded: none
  for (const status of ["same", "stand-in", "no keys"]) {
    assert.deepEqual(badges(row({ since: { version: 2, status, stages: [] } })), [], status);
  }
  assert.deepEqual(badges(row({ since: null })), []);
  assert.deepEqual(badges(row({ since: undefined, live: null, playable: null })), []);
  // accepted: the accepted badges stay as they were, the change badge comes after them
  assert.deepEqual(lib.segmentBadges(row({ accepted: { version: 1 }, acceptedSame: false, since: changed })).map((b) => b.label),
    ["accepted v1, changed", "changed since v2"]);
  assert.deepEqual(lib.segmentBadges(row({ accepted: { version: 3 }, acceptedSame: true, since: changed })).map((b) => b.label),
    ["accepted v3", "changed since v2"]);
  assert.deepEqual(lib.segmentBadges(row({ accepted: { version: 1 }, acceptedSame: false,
    since: { version: 2, status: "same", stages: [] } })).map((b) => b.label), ["accepted v1, changed"]);
});

test("segmentRows: since comes from the listing; null before it loads", () => {
  const since = { version: 3, status: "changed", stages: ["take"] };
  const withSince = { segments: listing.segments.map((s) => (s.id === "demo" ? { ...s, since } : s)) };
  const rows = lib.segmentRows(pieced, withSince);
  assert.deepEqual(rows.map((r) => r.since), [null, since]);
  assert.equal(lib.segmentRows(pieced, null)[1].since, null);
});

test("canAccept / canUnaccept: off for a stand-in, a piece not live, not playable or not loaded", () => {
  const row = (o) => ({ standIn: false, playable: true, live: true, accepted: null, ...o });
  assert.equal(lib.canAccept(row({})), true);
  assert.equal(lib.canAccept(row({ live: false })), false);
  assert.equal(lib.canAccept(row({ playable: false })), false);
  assert.equal(lib.canAccept(row({ standIn: true })), false);
  assert.equal(lib.canAccept(row({ live: null, playable: null })), false);
  assert.equal(lib.canUnaccept(row({})), false);
  assert.equal(lib.canUnaccept(row({ accepted: { version: 2 } })), true);
  assert.equal(lib.canUnaccept(row({ accepted: { version: 2 }, live: false })), false);
});

test("unplayableReason: stand-in and gone generation say why; playable says nothing", () => {
  const [intro, demo] = lib.segmentRows(pieced, listing);
  assert.match(lib.unplayableReason(intro), /stand-in/);
  assert.equal(lib.unplayableReason(demo), "");
  assert.match(lib.unplayableReason({ ...demo, playable: false }), /generation folder is gone/);
  // before the listing is loaded (or when it failed) nothing plays and nothing is commented
  assert.match(lib.unplayableReason(lib.segmentRows(pieced, null)[1]), /not loaded/);
});

test("usesStems: any toggle off, or always for the piece player; never without stems", () => {
  assert.equal(lib.usesStems({ narration: true, source: true }), false);
  assert.equal(lib.usesStems({ narration: true, source: false }), true);
  assert.equal(lib.usesStems({ narration: true, source: true }, true), true);
  assert.equal(lib.usesStems({}, true), false);
  assert.equal(lib.usesStems(null), false);
});

test("audioRoute: the stems or the video's audio; silent while the screen window plays the sound", () => {
  const all = { narration: true, source: true };
  const one = { narration: true, source: false };
  assert.deepEqual(lib.audioRoute(all), { videoMuted: false, stemsPlay: false });
  assert.deepEqual(lib.audioRoute(one), { videoMuted: true, stemsPlay: true });
  assert.deepEqual(lib.audioRoute(all, { screen: true }), { videoMuted: true, stemsPlay: false });
  assert.deepEqual(lib.audioRoute(one, { screen: true }), { videoMuted: true, stemsPlay: false });
  assert.deepEqual(lib.audioRoute(all, { always: true, screen: true }), { videoMuted: true, stemsPlay: false });
  assert.deepEqual(lib.audioRoute({}, { screen: true }), { videoMuted: true, stemsPlay: false });
  assert.deepEqual(lib.audioRoute(null), { videoMuted: false, stemsPlay: false });
});

test("screenSeekTarget: follows a paused master exactly, a playing one where it is now, within the drift not at all", () => {
  assert.equal(lib.screenSeekTarget({ t: 5, paused: true, at: 1000 }, 2, 9000), 5);
  assert.equal(lib.screenSeekTarget({ t: 5.04, paused: true }, 5, 9000), 5.04);  // one frame step
  assert.equal(lib.screenSeekTarget({ t: 5.041, paused: true }, 5.039, 9000), 5.041);  // across a frame edge
  assert.equal(lib.screenSeekTarget({ t: 5, paused: true, at: 1000 }, 5.00001, 9000), null);
  assert.equal(lib.screenSeekTarget({ t: 5, paused: false, rate: 2, at: 1000 }, 0, 1500), 6);
  assert.equal(lib.screenSeekTarget({ t: 5, paused: false, rate: 1, at: 1000 }, 5.6, 1500), null);
  assert.equal(lib.screenSeekTarget({ t: 5, paused: false, at: 2000 }, 0, 1000), 5);  // clocks a bit apart
  assert.equal(lib.screenSeekTarget({ t: 5, paused: false }, 0, 1000), 5);
  assert.equal(lib.screenSeekTarget({ t: NaN }, 0, 1000), null);
  assert.equal(lib.screenSeekTarget(null, 0, 1000), null);
});

test("screenChannel: one channel per main page; the bare name without an id", () => {
  assert.equal(lib.screenChannel("ab12"), "video-review-screen:ab12");
  assert.notEqual(lib.screenChannel("a"), lib.screenChannel("b"));
  assert.equal(lib.screenChannel(""), "video-review-screen");
});

test("pieceMedia: piece video and its two stems from the manifest folder; none for a stand-in", () => {
  const [intro, demo] = lib.segmentRows(pieced, listing);
  const m = lib.pieceMedia(demo, "renders");
  assert.equal(m.video, "renders/story_pieces/demo/draft/5d1e000000000000/piece.mov");
  assert.deepEqual(m.stems.map((s) => [s.track, s.label, s.path]), [
    ["narration", "Voice", "renders/story_pieces/demo/draft/5d1e000000000000/voice.wav"],
    ["source", "App sound", "renders/story_pieces/demo/draft/5d1e000000000000/source.wav"],
  ]);
  assert.deepEqual(lib.pieceMedia(intro, "renders"), { video: null, stems: [] });
});

test("piece time → film time: a + t, clamped to the segment; the anchor is a point on the segment item", () => {
  const demo = lib.segmentRows(pieced, listing)[1];
  assert.equal(lib.pieceToFilm(demo, 2.5), 12.5);
  assert.equal(lib.pieceToFilm(demo, 1.0004), 11);
  assert.equal(lib.pieceToFilm(demo, -1), 10);
  assert.equal(lib.pieceToFilm(demo, 99), 20);
  assert.equal(lib.pieceToFilm(demo, NaN), 10);
  const anchor = lib.pieceAnchor(demo, 2.5);
  assert.deepEqual(anchor, { t: 12.5, track: "segments", item: "demo" });
  assert.equal(lib.anchorTime(anchor), 12.5);
  assert.equal(lib.anchorLabel(anchor), "0:12.500");
  assert.equal(lib.commentedItems([{ version: 4, anchor }], 4).get("demo"), 1);
  // an edited segment-mode comment keeps its point: the item has no range in the form
  assert.deepEqual(lib.buildAnchor({ kind: "item", t: 12.5, track: "segments", item: { id: "demo", a: null, b: null } }),
    { t: 12.5, track: "segments", item: "demo" });
});

test("takes: names, labels, URLs and index facts", () => {
  assert.equal(lib.takeLabel(`${K1}.wav`, K1), "current");
  assert.equal(lib.takeLabel(`${K1}.prev.wav`, K1), "previous");
  assert.equal(lib.takeLabel(`${K1}.prev.2.wav`, K1), "previous 2");
  assert.equal(lib.takeLabel(`${K0}.wav`, K1), "earlier take 4ab0e1aa…");
  assert.equal(lib.takeLabel(`${K0}.prev.wav`, K1), "earlier take 4ab0e1aa… (previous)");
  assert.equal(lib.takeUrl(4, `${K1}.prev.3.wav`), `/takes/4/${K1}.prev.3.wav`);
  assert.equal(lib.takeUrl(4, "../x.wav"), null);
  assert.equal(lib.takeUrl(4, `${K1.toUpperCase()}.wav`), null);
  assert.equal(lib.takeUrl("4", `${K1}.wav`), null);
  assert.equal(lib.takeInfo({ text: "Hi", voice: "Kore", seed: 0, secs: 3.456 }), "“Hi” · voice Kore · seed 0 · 3.46 s");
  assert.equal(lib.takeInfo({ voice: "Kore", seed: null }), "voice Kore");
  assert.equal(lib.takeInfo(null), "");
});

test("oneTake: each sentence's A is its own slice of the shared take; a take of its own stays whole", () => {
  const spans = [[0, 3.448], [3.738, 6.539], [7.196, 9.58]];
  const one = {
    ...pieced,
    tracks: [{ ...pieced.tracks[0], items: [{ ...pieced.tracks[0].items[0], piece: {
      ...pieced.tracks[0].items[0].piece,
      takes: spans.map((_, k) => ({ item: `demo.s${k}`, key: K1, sha1: "e".repeat(40) })) } }] }],
  };
  const whole = { key: K1, text: "One. Two. Three.", voice: "Kore", seed: 7, secs: 9.58 };
  const oneListing = { segments: [{ id: "demo", live: true, playable: true, takes: spans.map(([a, b], k) => ({
    item: `demo.s${k}`, key: K1, a: { name: `${K1}.wav`, size: 10, mtime: 1 }, b: [], index: whole, slice: { a, b } })) }] };
  const takes = lib.segmentRows(one, oneListing)[0].takes;
  assert.equal(takes.length, 3);
  const slices = takes.map((t) => lib.takeSlice(t));
  assert.deepEqual(slices, [{ a: 0, b: 3.448, secs: 3.448 }, { a: 3.738, b: 6.539, secs: 2.801 },
                            { a: 7.196, b: 9.58, secs: 2.384 }]);
  const urls = takes.map((t, k) => lib.sliceUrl(lib.takeUrl(1, t.a.name), slices[k]));
  assert.deepEqual(urls, [`/takes/1/${K1}.wav#t=0.000,3.448`, `/takes/1/${K1}.wav#t=3.738,6.539`,
                          `/takes/1/${K1}.wav#t=7.196,9.580`]);
  assert.equal(new Set(urls).size, 3);  // three different slices, not three copies of the whole take
  assert.equal(lib.sliceInfo(whole, slices[1]), "voice Kore · seed 7 · 2.80 s · 3.74–6.54 s of the segment's one take");
  assert.equal(lib.sliceInfo(null, slices[2]), "2.38 s · 7.20–9.58 s of the segment's one take");  // no index line
  // a take of its own (no slice from the server): the whole file, the index line as before
  const plain = lib.segmentRows(pieced, listing)[1].takes[0];
  assert.equal(plain.slice, null);
  assert.equal(lib.takeSlice(plain), null);
  assert.equal(lib.sliceUrl(`/takes/4/${K1}.wav`, null), `/takes/4/${K1}.wav`);
  assert.equal(lib.sliceInfo(plain.index, null), lib.takeInfo(plain.index));
  // a slice that makes no sense is no slice
  for (const slice of [{ a: 2, b: 2 }, { a: -1, b: 2 }, { a: "0", b: 1 }, { a: 0 }, null]) {
    assert.equal(lib.takeSlice({ slice }), null);
  }
});

test("music slice: the film's music stem under a music segment, played from slice.a in sync", () => {
  const music = { path: "pitch.music.wav", a: 10, b: 20 };
  const withMusic = { ...listing, segments: [{ ...listing.segments[0], music }, { ...listing.segments[1], music }] };
  const [intro, demo] = lib.segmentRows(pieced, withMusic);
  assert.deepEqual(demo.music, music);
  assert.equal(intro.music, null);  // a stand-in plays nothing
  assert.equal(lib.segmentRows(pieced, listing)[1].music, null);  // a segment without music
  assert.equal(lib.segmentRows(pieced, null)[1].music, null);  // the listing not loaded yet
  assert.deepEqual(lib.musicSource(demo, 4),
                   { track: "music", label: "Music (film)", path: "pitch.music.wav", slice: { a: 10, b: 20, secs: 10 } });
  // a newer piece on disk: the slice is still the shown film's, and the label says which
  assert.equal(lib.musicSource({ ...demo, live: false }, 4).label, "Music (film v4)");
  assert.equal(lib.musicSource({ ...demo, music: { ...music, path: "out/../pitch.music.wav" } }, 4).path, "pitch.music.wav");
  for (const bad of [null, { a: 10, b: 20 }, { path: "x.wav", a: 5, b: 5 }, { path: "x.wav", a: "1", b: 2 }]) {
    assert.equal(lib.musicSource({ ...demo, music: bad }, 4), null);
  }
  assert.equal(lib.musicSource(intro, 4), null);
  // piece time → stem time: from slice.a, silent from the slice's end on (never the next segment's music)
  const slice = lib.musicSlice(music);
  assert.deepEqual(lib.stemPosition(slice, 0), { t: 10, play: true });
  assert.deepEqual(lib.stemPosition(slice, 3.25), { t: 13.25, play: true });
  assert.deepEqual(lib.stemPosition(slice, 10), { t: 20, play: false });
  assert.deepEqual(lib.stemPosition(slice, 12), { t: 20, play: false });
  assert.deepEqual(lib.stemPosition(slice, -1), { t: 10, play: true });
  assert.deepEqual(lib.stemPosition(null, 3.25), { t: 3.25, play: true });  // a piece's own stem follows the piece
  assert.deepEqual(lib.stemPosition(null, NaN), { t: 0, play: true });
});

test("pastSlice: a slice stem stops on its own clock at the slice's end", () => {
  const slice = lib.musicSlice({ path: "pitch.music.wav", a: 10, b: 20 });
  assert.equal(lib.pastSlice(slice, 19.99), false);
  assert.equal(lib.pastSlice(slice, 20), true);
  assert.equal(lib.pastSlice(slice, 20.2), true);  // a frame past the end: the next segment's music, stopped
  assert.equal(lib.pastSlice(slice, NaN), false);
  assert.equal(lib.pastSlice(null, 99), false);  // a piece's own stem has no end of its own
});

test("unplayableReason: a stand-in over a built piece says so, not that no piece was built", () => {
  const [intro] = lib.segmentRows(pieced, listing);
  const built = { ...intro, disk: { gen: "abc123", mode: "final" } };
  assert.match(lib.unplayableReason(built), /stand-in/);
  assert.match(lib.unplayableReason(built), /piece built for this segment/);
  assert.match(lib.unplayableReason(built), /without --stand-in/);
  assert.doesNotMatch(lib.unplayableReason(built), /no piece was built/);
  assert.match(lib.unplayableReason({ ...intro, disk: null }), /no piece was built/);
  // the listing not loaded: whether a piece is on disk is unknown, so the text claims neither
  const unknown = lib.segmentRows(pieced, null)[0];
  assert.match(lib.unplayableReason(unknown), /stand-in/);
  assert.doesNotMatch(lib.unplayableReason(unknown), /no piece was built|built for this segment/);
});

test("pastSlice: a oneTake slice that ends at the file's end stops on `ended`", () => {
  const slice = lib.takeSlice({ slice: { a: 9.092, b: 12.908 } });
  assert.equal(lib.pastSlice(slice, 12.9078), false);  // the file's last sample: the clock never reaches b
  assert.equal(lib.pastSlice(slice, 12.9078, true), true);  // the element ended: that is the slice's end
  assert.equal(lib.pastSlice(slice, NaN, true), true);
  assert.equal(lib.pastSlice(null, 12.9078, true), false);  // no slice: a whole take plays to its end as is
});

test("partsPath: the review video's stem + .parts.json", () => {
  assert.equal(lib.partsPath("trailer_hd.mp4"), "trailer_hd.parts.json");
  assert.equal(lib.partsPath("versions/v8/film.v1.mp4"), "versions/v8/film.v1.parts.json");
  assert.equal(lib.partsPath("dir.x/film"), "dir.x/film.parts.json");
  assert.equal(lib.partsPath(null), null);
});

test("partsRows: parts order and times, joined with the version's rows by id", () => {
  const vrows = [
    { id: "c01", a: 0, b: 5, text: "one", track: "segments", item: { id: "c01" }, piece: { gen: "g1" }, standIn: false,
      accepted: { version: 9 }, acceptedSame: true, music: { path: "m.wav", a: 0, b: 5 } },
    { id: "c02", a: 4.75, b: 10, text: "two", track: "segments", item: { id: "c02" }, piece: { gen: "g2" }, standIn: false,
      accepted: null, acceptedSame: null, music: null },
  ];
  const parts = { format: "narrated-video-parts", version: 1, total: 15, segments: [
    { id: "c02", a: 0, b: 6, text: "", piece: { gen: "g2new", path: "p/c02.mov" } },
    { id: "c09", a: 6, b: 9, text: "new", piece: { gen: "g9", path: "p/c09.mov" } },
    { id: "c01", a: 9, b: 14, text: "uno", piece: { gen: "g1", path: "p/c01.mov" } },
    { id: "c05", a: 14, b: 15, text: "", piece: { mode: "final", standIn: true } },
  ] };
  const rows = lib.partsRows(parts, vrows);
  assert.deepEqual(rows.map((r) => r.id), ["c02", "c09", "c01", "c05"]);
  const [c02, c09, c01, c05] = rows;
  assert.equal(c02.source, "disk");
  assert.deepEqual([c02.pa, c02.pb, c02.secs, c02.a, c02.b], [0, 6, 6, 4.75, 10]);  // parts time; film time of the version
  assert.equal(c02.text, "two");  // no text in the parts: the version's
  assert.equal(c02.changed, true);
  assert.equal(c02.acceptedSame, false);
  assert.equal(c09.inVersion, false);
  assert.equal(c09.item, null);
  assert.equal(c09.a, null);
  assert.equal(c01.changed, false);
  assert.equal(c01.acceptedSame, true);
  assert.deepEqual(c01.music, { path: "m.wav", a: 0, b: 5 });
  assert.equal(c05.standIn, true);
  assert.equal(c05.playable, false);
  assert.deepEqual(lib.partsBadges(c02, 9).map((b) => b.label), ["changed since v9"]);
  assert.deepEqual(lib.partsBadges(c09, 9).map((b) => b.label), ["not in v9"]);
  assert.deepEqual(lib.partsBadges(c01, 9).map((b) => b.label), ["accepted v9"]);
  assert.deepEqual(lib.partsBadges(c05, 9).map((b) => b.label), ["stand-in"]);
  assert.deepEqual(lib.partsRows({ format: "other" }, vrows), []);
  assert.equal(lib.pieceMedia(c02, "").video, "p/c02.mov");  // parts paths are the review folder's
});

test("partText: a part without text borrows only a short version text (a chapter note pushed the player down)", () => {
  assert.equal(lib.partText("own", "version"), "own");
  assert.equal(lib.partText("", "short"), "short");
  assert.equal(lib.partText("", "x".repeat(lib.PART_FALLBACK_MAX)), "x".repeat(200));
  assert.equal(lib.partText("", "x".repeat(lib.PART_FALLBACK_MAX + 1)), "");
  assert.equal(lib.partText(undefined, undefined), "");
  const vrows = [{ id: "c09", a: 0, b: 5, text: "n".repeat(1740), track: "segments", item: { id: "c09" }, piece: { gen: "g" },
    standIn: false, accepted: null, acceptedSame: null, music: null }];
  const parts = { format: "narrated-video-parts", version: 1, total: 5,
    segments: [{ id: "c09", a: 0, b: 5, text: "", piece: { gen: "g", path: "p.mov" } }] };
  assert.equal(lib.partsRows(parts, vrows)[0].text, "");
});

test("disk comments: the real place (part, piece time, gen) in a tag; the film anchor on the nearest version segment", () => {
  const vrows = [
    { id: "c01", a: 0, b: 5, text: "one", track: "segments", item: { id: "c01" }, piece: { gen: "g1" }, standIn: false },
    { id: "c02", a: 4.75, b: 10, text: "two", track: "segments", item: { id: "c02" }, piece: { gen: "g2" }, standIn: false },
  ];
  const parts = { format: "narrated-video-parts", version: 1, total: 18, segments: [
    { id: "c00", a: 0, b: 2, text: "new first", piece: { gen: "g0", path: "p/c00.mov" } },
    { id: "c01", a: 2, b: 7, text: "", piece: { gen: "g1", path: "p/c01.mov" } },
    { id: "c02", a: 7, b: 15, text: "", piece: { gen: "5db23bd3e1f0a9c2", path: "p/c02.mov" } },  // longer: 8 s, was 5.25
    { id: "c11b", a: 15, b: 18, text: "new", piece: { gen: "g11b", path: "p/c11b.mov" } },
  ] };
  const rows = lib.partsRows(parts, vrows);
  const [c00, c01, c02, c11b] = rows;
  // a part that got longer: the film anchor clamps to the version's segment, the place keeps the real time
  const place = lib.diskPlace(c02, 7.25);
  assert.deepEqual(place, { part: "c02", t: 7.25, gen: "5db23bd3e1f0a9c2" });
  assert.deepEqual(lib.diskAnchor(c02, 7.25, rows), { t: 10, track: "segments", item: "c02" });
  assert.deepEqual(lib.diskAnchor(c01, 1.5, rows), { t: 1.5, track: "segments", item: "c01" });
  assert.equal(lib.diskPlace(c02, 99).t, 8);  // clamped to the piece
  assert.equal(lib.diskPlace(c02, -1).t, 0);
  assert.equal(lib.diskPlace(c02, NaN).t, 0);
  // a part not in the version: the end of the version segment before it, else the start of the first
  assert.deepEqual(lib.diskAnchor(c11b, 2.3, rows), { t: 10, track: "segments", item: "c02" });
  assert.deepEqual(lib.diskAnchor(c00, 1, rows), { t: 0, track: "segments", item: "c01" });
  assert.deepEqual(lib.diskAnchor(c11b, 1, [c11b]), { t: 0 });  // no version segment at all
  // the tag: written and read back
  const tag = lib.diskTag(lib.diskPlace(c11b, 2.3));
  assert.equal(tag, "[part c11b · 2.300 s · gen g11b]");
  const text = lib.withDiskTag(place, "  slower here ");
  assert.equal(text, "[part c02 · 7.250 s · gen 5db23bd3e1f0a9c2] slower here");
  assert.deepEqual(lib.parseDiskTag(text), { place, text: "slower here" });
  assert.deepEqual(lib.parseDiskTag("[part x · 1.000 s · gen -] a"), { place: { part: "x", t: 1, gen: null }, text: "a" });
  assert.deepEqual(lib.parseDiskTag("plain [part c02 · 1.000 s · gen g] text"), { place: null, text: "plain [part c02 · 1.000 s · gen g] text" });
  assert.deepEqual(lib.parseDiskTag(null), { place: null, text: "" });
  assert.equal(lib.diskLabel(place), "part c02 · 0:07.250 · gen 5db23bd3");
  assert.equal(lib.diskLabel({ part: "x", t: 1, gen: null }), "part x · 0:01.000");
});

test("nextPlayable: skips stand-ins; null at the end; from null starts at the first", () => {
  const rows = [{ id: "a" }, { id: "b", standIn: true }, { id: "c", playable: false }, { id: "d" }];
  assert.equal(lib.nextPlayable(rows, "a").id, "d");
  assert.equal(lib.nextPlayable(rows, "d"), null);
  assert.equal(lib.nextPlayable(rows, null).id, "a");
});
