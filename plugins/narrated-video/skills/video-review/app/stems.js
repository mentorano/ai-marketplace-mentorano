// Stem mute: with every toggle on, the video plays its own audio. With any toggle off, the video
// is muted and the stems play as <audio> elements kept in sync with it. The mix is approximate.
// While the video plays on another screen (setScreen) this page is silent: video muted, no stems.

import { audioRoute, mediaUrl, needsResync } from "./lib.js";

export class StemMixer {
  /** alwaysStems: the video stays muted and the stems always play (the segment piece player). */
  constructor(video, { alwaysStems = false } = {}) {
    this.video = video;
    this.alwaysStems = alwaysStems;
    this.stems = [];      // [{track, label, path, audio, on}]
    this.active = false;  // stems are playing instead of the video's audio
    this.screen = false;  // the video plays on another screen, which plays the sound
    const sync = () => this.sync(true);
    for (const ev of ["play", "playing", "seeked", "ratechange"]) video.addEventListener(ev, sync);
    video.addEventListener("pause", () => this.pauseAll());
    video.addEventListener("waiting", () => this.pauseAll());
    video.addEventListener("timeupdate", () => this.sync(false));
  }

  /** Replaces the stems (a version switch). sources = stemSources(...). */
  load(sources) {
    this.stop();
    for (const s of this.stems) { s.audio.removeAttribute("src"); s.audio.load(); }
    this.stems = sources.map((s) => {
      const audio = new Audio();
      audio.preload = "auto";
      audio.src = mediaUrl(s.path);
      return { ...s, audio, on: true };
    });
    this.apply();
  }

  toggles() {
    return Object.fromEntries(this.stems.map((s) => [s.track, s.on]));
  }

  set(track, on) {
    const stem = this.stems.find((s) => s.track === track);
    if (!stem) return;
    stem.on = on;
    this.apply();
  }

  /** on: the sound moved to another screen (⧉ Detach video); this page goes silent until it comes back. */
  setScreen(on) {
    this.screen = Boolean(on);
    this.apply();
  }

  /**
   * Routes the sound as the toggles, alwaysStems and the screen say (audioRoute): the video's audio, the stems,
   * or nothing. The page has no mute of its own, so video.muted is set here and only here.
   */
  apply() {
    const route = audioRoute(this.toggles(), { always: this.alwaysStems, screen: this.screen });
    this.video.muted = route.videoMuted;
    if (!route.stemsPlay) {
      this.stop();
      return;
    }
    this.active = true;
    for (const s of this.stems) s.audio.muted = !s.on;
    this.sync(true);
  }

  stop() {
    this.active = false;
    this.pauseAll();
  }

  pauseAll() {
    for (const s of this.stems) s.audio.pause();
  }

  sync(force) {
    if (!this.active) return;
    const v = this.video;
    for (const s of this.stems) {
      const a = s.audio;
      a.playbackRate = v.playbackRate;
      a.volume = v.volume;
      if (force || needsResync(v.currentTime, a.currentTime)) {
        try { a.currentTime = v.currentTime; } catch { /* not loaded yet */ }
      }
      // buffering or seeking keeps paused=false while the picture stands still (readyState < 3)
      if (v.paused || v.ended || v.seeking || v.readyState < 3) a.pause();
      else if (a.paused) a.play().catch(() => {});
    }
  }
}
