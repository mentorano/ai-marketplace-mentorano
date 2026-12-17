// The second-screen page of video review (⧉ Detach video): only the video, on black, synced from the main page
// over a BroadcastChannel. The main page is the master: it posts {t, paused, rate, src}; this page follows it,
// seeks when it drifts more than 0.25 s (paused: to the very frame), and plays the sound (the main page is silent
// while we are here). The channel is the opener's own (#id in the URL), so another review tab never drives us.

import { screenChannel, screenSeekTarget } from "./lib.js";

const video = document.getElementById("video");
const hint = document.getElementById("hint");
const bc = new BroadcastChannel(screenChannel(decodeURIComponent(location.hash.slice(1))));
let last = null;

function apply(m) {
  last = m;
  if (m.src && video.getAttribute("src") !== m.src) {
    video.setAttribute("src", m.src);
    video.load();
  }
  if (Number.isFinite(m.rate) && video.playbackRate !== m.rate) video.playbackRate = m.rate;
  if (video.readyState >= 1) {
    const target = screenSeekTarget(m, video.currentTime, Date.now());
    if (target !== null) video.currentTime = target;
  }
  if (m.paused && !video.paused) video.pause();
  else if (!m.paused && video.paused) {
    video.play().catch((err) => {
      // a pause() while play() was pending rejects it too (AbortError): that must not start the video again
      if (err.name !== "NotAllowedError" || !last || last.paused) return;
      // autoplay with sound blocked: play muted until the first click here
      video.muted = true;
      video.play().catch(() => {});
    });
  }
}

video.addEventListener("loadedmetadata", () => { if (last) apply(last); });
bc.addEventListener("message", (e) => {
  const m = e.data || {};
  if (m.type === "state") apply(m);
});
bc.postMessage({ type: "hello" });
addEventListener("pagehide", () => bc.postMessage({ type: "bye" }));

function toggleFullscreen() {
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  else document.documentElement.requestFullscreen().catch(() => {});
}

// a click: sound on (it may have started muted) and full screen; a double click toggles it back
document.addEventListener("click", () => {
  video.muted = false;
  if (!document.fullscreenElement) toggleFullscreen();
});
document.addEventListener("dblclick", toggleFullscreen);
document.addEventListener("keydown", (e) => {
  if (e.key === "f" || e.key === "F") { video.muted = false; toggleFullscreen(); }
});
document.addEventListener("fullscreenchange", () => { hint.hidden = Boolean(document.fullscreenElement); });
