---
name: pitch-video
description: Use when asked to make a concept, pitch, product presentation, game demo, trailer or explainer video of a local web app or game with a synthetic voice-over; also on one or two narrators (Gemini TTS, voice and style per segment), the app's own sound ducked under the voice, a music bed, captions and arrows burned into the picture, motion scenes rendered from HTML, stills, a size budget, or fixing the sound, sync or one mispronounced line of such a video.
---

# Pitch, trailer and explainer video with a TTS voice-over

The voice comes first. Write the narration, generate it and time it; then fit the picture to
those times. The picture is a list of **segments**: rendered slides, clips of a recording of
the app **with its own sound**, motion **scenes** rendered frame by frame from HTML, and
**stills** you bring. One storyboard JSON drives everything.

This skill differs from `tutorial-video` by design: tutorials keep one style and forbid
subtitles burned into the picture; a pitch burns captions in and may use two narrators.

Scripts live in the plugin. Set these once per shell:

```bash
export S="${CLAUDE_PLUGIN_ROOT}/skills/pitch-video/scripts"   # storyboard, build, check, film_lint, recorders
export SH="${CLAUDE_PLUGIN_ROOT}/shared/scripts"              # tts.py, transcribe.py, mix.py, requirements.txt
export W="$PWD/tmp/video-<name>"                              # the work folder; keep it gitignored
export SB="$W/pitch.json"                                     # the storyboard
mkdir -p "$W" tmp/claude-logs
```

Every command takes the storyboard path. All relative paths inside it resolve against the
storyboard's folder, so a second storyboard can reuse the recordings of a sibling one with
`../`. Outputs land next to it: `<stem>.mp4 .sheet.jpg .md .voice.wav .source.wav
.timeline.json`, `.music.wav` when the storyboard has a `music` block, and `.said.txt` and
`.srt` on request (`<stem>` = `out` without `.mp4`); `build`, `draft` and `assemble` also write
`<stem>.manifest.json` for review. The voice cache is `tts/<hash>.wav` with `tts/index.jsonl`,
the stress cache `tts/stress/`, rendered scenes are `scenes-out/`, pieces `<stem>_pieces/`.

Requirements: Python 3.10+ with numpy, Node 18+ with Playwright in a folder of your own (never
the app's tree), `ffmpeg`/`ffprobe` with `libx264`, `ebur128`, `silencedetect`, `loudnorm`,
`xstack`. No animation library, no transcriber and no image provider is required.

```bash
python3 -m venv "$W/.venv" && "$W/.venv/bin/pip" install -r "$SH/requirements.txt"
export PY="$W/.venv/bin/python"
npm install --prefix "$W/.node" playwright@1.64.1 && npx --prefix "$W/.node" playwright install chromium
export PLAYWRIGHT_DIR="$W/.node"
```

With `uv`: `uv run --no-project --with numpy python3 "$S/build.py" …`; add `--with 'google-auth[requests]'`
for Vertex AI.

A worked example is in `${CLAUDE_PLUGIN_ROOT}/skills/pitch-video/examples/`:
`storyboard.example.json` (slide, clip, scene and still, two voices, a pause),
`scene.example.html` (a seekable scene without any library) and `demo-game.html` (a small
local page with WebAudio beeps and `window.__state()` to record).

## Flow

1. **Know the app first.** Read its docs and its test parameters (seed, demo mode, a level
   switch), and find a state function the page exposes, such as `window.__state()`; it becomes
   the recorder's `--probe`. Record the final picture only after the app itself is reviewed
   and fixed; otherwise expect 2–3 versions of the video.
2. **Write the story** in `$SB`, starting from the example: structure, length, tone, one or
   two narrators, pauses for the app's sound. See [story.md](reference/story.md), and read
   [editing.md](reference/editing.md) before the first recording: what the picture shows and when
   (every word on screen is spoken, the shot arrives on its phrase, the product's chrome hidden,
   the payoff held), the rules one owner's comments repeated over 13 versions. Validate
   while you write; `--no-media` accepts recordings, scenes and images that do not exist yet:
   ```bash
   python3 "$S/storyboard.py" "$SB" --no-media
   ```
   It prints every error and warning, exits 2 on errors, else `OK <n> segments, <m> sentences`.
   Unknown keys are errors (a typo such as `"sya"` does not pass); keys starting with `_` are
   ignored.
   Once it says `OK`, self-review the story with the skill `utils:self-review` (not in the
   Skill list → the same steps by hand) against the owner's brief, before any voice is
   generated: every point the owner asked for is said, names and numbers are right, and
   nothing is said that the app does not show. Run the check again after any change. The check
   proves the schema, not the story; a wrong line found after TTS costs a new take.
3. **Check the TTS credentials** before any audio; the check prints the backend and the
   credential type, never a key or token:
   ```bash
   "$PY" "$SH/tts.py" --check-credentials
   ```
   `GEMINI_API_KEY` set selects the Gemini API; otherwise Vertex AI with `GOOGLE_CLOUD_PROJECT`
   and a service account key or ADC. See [tts.md](../../shared/reference/tts.md#credentials).
4. **Voice first.** Generate and time the narration before any picture exists:
   ```bash
   L=tmp/claude-logs/voice-$(date +%Y%m%d-%H%M%S).log; "$PY" "$S/build.py" voice "$SB" > "$L" 2>&1; tail -n 30 "$L"
   ```
   It writes `<stem>.voice.wav`, `<stem>.timeline.json` and `<stem>.md` (every segment with
   `m:ss–m:ss`, captions and pauses). Listen to `.voice.wav` in full. These times hold for
   `draft` and `build` too, so make the scenes and cut the music to them. A segment's length
   is its voice plus `pre`/`post`, or `secs` if longer, in whole frames. `voice`, `draft` and
   `build` take `--gemini-transport interactions|generate` and pass it to `tts.py` (default
   `interactions`; the API key path only).
5. **Record** each source clip of the app with its sound (details in
   [sources.md](reference/sources.md#recording-with-sound)):
   ```bash
   L=tmp/claude-logs/rec-play-$(date +%Y%m%d-%H%M%S).log
   node "$S/record_source.cjs" --url "/index.html?demo=1&seed=3" --serve <app dir> --port 8894 \
     --out "$W/rec/play.mp4" --secs 40 --warm 3 --probe "window.__state()" > "$L" 2>&1; tail -n 5 "$L"
   ```
   `--serve` starts the recorder's own server on `--port` and stops with exit 2 when that port
   already answers (another server runs there); `--port auto` takes a free port and prints
   `serving <dir> on http://127.0.0.1:<port>/`. Without `--serve` the recorder records
   whatever answers on the port. The summary line reads `<out> · N frames (F fps) · audio
   recording starts S s from the first frame (incl. -0.05 s recorder lag; negative = before it; sync is checked by --clap), <volume> · E page errors · R failed requests`
   (a negative S is about −`--warm` only when the page makes its AudioContext at load; `--warm` itself is the
   pause after load on every recording, default 3 s; `--clap` checks the sync); `audio NONE` and
   `WARNING: audio NONE …` mean the page made no sound. The file then has no audio stream (meta `"audio": false`, `--clap` prints `SKIPPED`), the segment's bed is
   `none` and its silence is a `WARN`; if the clip should be heard, find out why the page was
   silent and record again. Fewer than 2 screencast
   frames stops with exit 1: the page does not repaint, add `--pulse`. At most 2 recordings run at once (a third
   Chrome broke the timing); a third recorder waits for a slot and prints `waiting for a record
   slot`. The 2 slots are shared by every recorder with the same `TMPDIR`, so plan at most 2
   recordings at a time across all helpers, not one per helper: in one project recorders waited
   8 and 17 minutes for a slot. Use clips of 15–75 s. Place a moment of the app in the voice
   with `find` on the probe log and `sync` on a sentence or a pause.
   When the video has music, record the app **with its own music off** and its other
   sounds on, if the app has such a switch: music baked into a recording cannot be taken out,
   and one project recorded 17 segments again for that. A take whose captured sound has a mean
   level under `--min-level` (default −60 dB) is refused with exit 1 (`REFUSED: the take is
   silent …`): the sound went somewhere the recorder did not hear. For a film, hide the product's
   chrome with an injected stylesheet ([sources.md](reference/sources.md#film-mode)). A take can be broken while the
   recorder reports nothing: its `errors` hold page and console errors and failed requests, but
   say nothing about late or missing sound, and `rec/<name>.json` keeps neither the served app's
   revision nor its sound switches. Check
   every take by hand before you cut it and write those down yourself; see
   [sources.md](reference/sources.md#check-every-take).
6. **Scenes and stills.** Write `scenes/<name>.html` against the page contract
   (`window.__seek(t)`, `window.__ready`); `build` renders each scene frame by frame for exactly
   its segment's length. A scene loads only files inside its own folder: a request elsewhere (the
   internet, `../`), or a missing file, fails the render. Put stills in `img/`. See [sources.md](reference/sources.md#motion-scenes).
7. **Draft:** half size (960×540 at the default), fast, no size budget; its last line says
   `video draft`. Look at `.sheet.jpg` and read `.md`. Judge slide text and line wraps on full-size
   frames, never on the draft:
   ```bash
   L=tmp/claude-logs/draft-$(date +%Y%m%d-%H%M%S).log; "$PY" "$S/build.py" draft "$SB" > "$L" 2>&1; tail -n 30 "$L"
   ```
8. **Build** the final 1920×1080 30 fps H.264 with AAC 128k, fitted to `maxMB` (24 MiB by
   default) with 2 passes:
   ```bash
   L=tmp/claude-logs/build-$(date +%Y%m%d-%H%M%S).log; "$PY" "$S/build.py" build "$SB" --transcribe > "$L" 2>&1; tail -n 30 "$L"
   ```
   `--mb N` overrides the budget, `--srt` also writes `.srt` from the sentences (the captions
   stay burned in), `--keep` keeps `<stem>_work/`. The last line is
   `<out> · m:ss (T s) · X MiB · video vK kbit/s · n segments`. Exit 1 means built but over
   the budget (`OVER the budget: …`) or a piece check failed (also, for `piece` and `assemble`,
   a segment over its `maxSecs` or a stale or missing piece), or a TTS request, a `oneTake`
   split or an ffmpeg step failed, and then nothing may be built; exit 2 a bad storyboard, usage, a
   missing tool, another `build.py` holding a lock, or a Bulgarian line that bg-stress could not
   mark (see [Voice](#voice)). `--transcribe` writes `.said.txt`, transcribed per segment.
9. **Check with numbers** and keep them for the report:
   ```bash
   L=tmp/claude-logs/check-$(date +%Y%m%d-%H%M%S).log; "$PY" "$S/check.py" "$SB" --hear > "$L" 2>&1; tail -n 40 "$L"
   ```
   It reads `.timeline.json`, `.voice.wav`, `.source.wav`, `.music.wav` (with music) and the
   mp4. One line per measure and `WARN:` lines, then `OK` or `NOT OK: <reasons>` (exit 0 / 1; 2
   when files or tools are missing). `--language TAG` overrides the storyboard's for `--hear`.
   What each rule means and how to fix it:
   [audio-mix.md](../../shared/reference/audio-mix.md#numeric-check-thresholds).
10. **Final check** (below).

## Voice

- The style goes in the storyboard's `style` (per segment if needed); `tts.py` sends it in
  `speech_metadata.style`, never in the text. Written in the text, it is read aloud.
- Default voice `Charon` with a presenter style (`STYLE_PITCH` in `storyboard.py`). Two
  narrators: `voice` and `style` per segment, in turns; see
  [story.md](reference/story.md#two-narrators).
- `build` generates each sentence once and caches it under a hash of everything that changes
  the audio: model, voice, style, the text as sent (after the lexicon and, in Bulgarian, the
  stress marks), takes, the target pitch, the transport. A caption change costs no TTS request; a lexicon fix regenerates only the lines
  it changes. Every sentence is trimmed to the speech and normalised to −16 LUFS.
- **A take the owner approved by ear is data, not cache.** Never delete a file from `tts/` and
  never copy takes into a second cache. `redo` never overwrites an earlier take: it moves the
  old one to the first free name of `<key>.prev.wav`, `<key>.prev.2.wav`, `<key>.prev.3.wav` …
  and prints `previous take: <path>`. It claims that name with an exclusive create, so two
  `redo` runs on storyboards that share `tts/` never get the same one. `tts/` sits next to
  the storyboard, so keep one work folder that every checkout and helper builds from.
  `voice`, `redo`, `draft` and `build` take `<stem>_work.lock` (per `out`), then `tts/.lock`
  (per folder), without waiting: a second run on the same `out` stops with exit 2 and
  `another build.py writes <stem>.*`, one on another storyboard of the same folder with
  `another build.py writes takes in <tts>`; rerun it when the first has finished. `frame` takes
  no lock. The lock files stay on disk and block nothing once their run has ended.
  A run deletes only the unfinished TTS files (`<key>.<pid>.tmp.*`) of processes that no
  longer run. In one long project a tool that deleted a segment's takes whenever its text
  changed cost a fix or a review round 7 times, once right after a take had been copied in; see [build-and-storage.md](../../shared/reference/build-and-storage.md#takes).
- Each new take adds one JSON line to `tts/index.jsonl`: key, segment, text and the text sent,
  voice, model, the kept take's seed, takes, temperature, seconds, characters, s/char and time.
- **Bulgarian lines are stressed automatically.** When the storyboard's `language` is
  Bulgarian (`bg`, `bg-BG`), every command that can voice (`voice`, `draft`, `build`, `piece`,
  `assemble`, `redo`) first sends every Bulgarian line of the board to bg-stress and voices the
  marked text: the lexicon, then precomposed ѝ/ѐ split into the letter + U+0300, acute →
  grave, then the server's grave marks (U+0300; the voice ignores the acute). The answers are
  cached in `tts/stress/`, so a repeat run costs no request and needs no server. The take's
  cache key is taken after the marks: a line whose sent text gains marks gets a new key and is
  voiced once more; Latin-only lines, lines without a word of two
  vowels and lines you marked fully keep their take. Captions and `.srt` never show
  the added marks. An unstressed Bulgarian line is never voiced: the TTS step refuses it with
  exit 2. On a cache miss the stress needs `BG_STRESS_URL` (plus `BG_STRESS_API_KEY` unless the
  server is local: 127.0.0.1, localhost, ::1), the bgm-stress plugin (the local bgmstress model, needs
  `uv`) or the bg-stress plugin (a private server's client) installed; without them
  the command stops with exit 2 before any TTS request and prints the
  fix. `status` and `film_lint.py` only read the cache: a line not stressed yet shows
  `take: stress pending (run build.py piece --seg <id>)` and its take counts as missing. A
  stand-in with no `secs` and no piece whose line gains marks (its older take keeps the old key) has no
  current take, so
  `assemble` stops with `stand-in <id>: no length (no secs, no take, no earlier piece)`;
  stressing alone gives no length: voice it (`build.py voice`, or `piece --seg <id>`) or give
  it `secs`.
- On a server answer, `build.py` prints the words bg-stress is unsure of as
  `stress check: <label>: <word> (<source>, conf <conf>)`, and every „дали“ it marked as the
  particle as `stress check: <label>: дали marked да̀ли; if it is the verb, mark далѝ in the
  spoken text`. The words are kept in the cache; a cache hit prints none, only the run summary
  `stress: <n> line(s) from cache, <m> from bg-stress (or bgm-stress), <c> word(s) to check (film_lint lists
  them)`, so read them on a rerun with `film_lint.py`. Listen to those lines. See
  [languages.md](../../shared/reference/languages.md#automatic-stress).
- **A wrong stress is fixed in the sentence's `tts`**, never in its `text`: write
  `{"text": "...", "tts": "... далѝ ..."}` or use `redo --fix` (below). A mark in `text` shows in
  the captions, and `film_lint.py` warns about it. Your own marks reach bg-stress as given and
  are kept. Never retype or paste marked text from a terminal: a paste turned the combining
  mark into a precomposed letter, and one take was lost
  ([languages.md](../../shared/reference/languages.md#stress-marks)).
- **Opt-out, for a draft while the server is down:** `--no-stress` on `build.py` and
  `film_lint.py`, or `"stress": false` at the top of the storyboard. Every run then warns
  `WARNING: stress marks are OFF …`: homographs will be misread, and pieces made with stress on
  become stale. The keys are then those of the unmarked text, so a film voiced
  without marks assembles from its old takes.
- At most 3 TTS requests are open at once (more get HTTP 429); `build` schedules that itself.
  Short lines (≤ 45 characters) make 6 takes each unless `takes` says otherwise; a trailer of
  many short lines costs 6× the requests, so draft with `"takes": 2` and drop it for the final
  build (`takes` is part of the cache key, so those lines are generated again).
- Report the voice and the model from the log, never from memory. The build/voice log has
  one line per segment: `segment i: <kind> · voice <V> · model <M> · <at>+<d> s`. Name voice
  and model in a report from there.

## Fixing one line

A mispronounced or wrong sentence is regenerated alone, not the whole video:

```bash
"$PY" "$S/build.py" redo "$SB" --say "<part of the sentence>" --fix "<what TTS should read>"
```

On a `"oneTake": true` segment, `redo` voices the whole segment in one request and says so
(`segment <id> is oneTake: redo voices the whole segment (n sentences) in one request`): every
sentence of it gets a new take, not only the one you named.

`--fix` writes `{text, tts}` into the file that holds the sentence (the storyboard, or an
included segment's own file; captions and `.md` keep `text`, TTS reads `tts`), keeping its
indentation. `redo` (also with `--fix`) moves the old take to
`tts/<old key>.prev.wav`, or to `.prev.2.wav`, `.prev.3.wav` … when that name is taken, and
prints the path as `previous take: …`; when the old key is not regenerated and another item
still uses it (the same cache key, not only the same text), it copies the take there instead
and the cache keeps it. To undo: put each changed storyboard item back
exactly as it was before the redo (the same `text` and, if it had one, the same `tts`), so the
cache key is the old one again, then rename the printed `tts/<old key>.prev[.N].wav` back to
`tts/<old key>.wav`; any earlier take of that key is restored the same way. The key also
covers the lexicon, voice, style, takes and transport, so those must be unchanged too. Use the same `--gemini-transport` on
`redo` and on the next `build` as on the earlier runs: the transport is part of the cache key,
so a different one generates every line again.
When the part matches several sentences, `redo` exits 2 and lists each as
`--at <segment>:<item>  <voice>  <text>`; pick one with `--at i:k`, or apply to all with
`--all` (each distinct voice/style of that line is regenerated). It ends with
`now: build.py build <sb> (only n line(s) are new; …)`; run that. Stress
marks and homographs: [languages.md](../../shared/reference/languages.md#homographs). For a
`stress check:` word that bg-stress got wrong, `--fix` the spoken text with your own mark
(„дали“ marked „да̀ли“ where the verb „далѝ“ is meant).

## Sound

- The app's sound is measured per clip and kept `duck` dB (22) under the voice while the
  narrator talks, `open` dB (3) under it in pauses and voice-free stretches of 1 s or more.
  Short breaths between sentences stay ducked, so the sound does not pump.
- A `{"pause": s}` item makes the narrator wait so the app can be heard; its caption says what
  is heard. `check` fails a pause with nothing under it, where the app sound and the music
  (their power sum) are more than 25 dB under the voices' median ("move the pause onto the
  sound or under music"), and a pause without a caption. Music at its default level passes
  that rule, but a pause exists for the app's sound: put it there. See
  [story.md](reference/story.md#pauses).
- A segment with no sound of its own (a slide, a still, a scene) is silent unless the
  storyboard has a `slideBed` (a stretch of a recording's even background sound, ducked the
  same way) or the segment has music; so is a clip whose recording has no audio stream. The
  timeline marks such a segment `bed: none`. `check` reports its silence as `WARN`
  (narration-only is valid), but a hole in the final sound over a bed or music is `NOT OK`.
- Audio stays PCM in every piece and is encoded to AAC once, at the end. Details and numbers:
  [audio-mix.md](../../shared/reference/audio-mix.md).

### Music

**No music by default.** The top-level `music` block names the file and its levels and plays
nothing by itself; music plays only in the segments marked `"music": true`:

```json
"music": {"file": "music/bed.wav", "under": -14, "open": -3, "from": 0, "fadeIn": 1, "fadeOut": 2, "ramp": 0.35},
"segments": [{"slide": {"layout": "title", "title": "…"}, "music": true, "say": "…"}, …]
```

- Consecutive marked segments form one run; the music does not stop at a join inside it. Each
  run starts the track at `from` (looped when the track is shorter), fades in over `fadeIn` s
  (default 1, 0–10) and out over `fadeOut` s (default 2). Inside a run the voice ducks it as
  before. A stand-in inside a run is muted and the run goes on after it.
- A `music` block with no marked segment is an error (exit 2):
  `music: since 0.6.0 the music plays only in segments with "music": true; add it to the
  segments that should have music, or remove the block`. `"music": true` without the block:
  `segments[<i>].music: needs the top-level music block with the file`.
- Music helps under a title or an opening, a wordless montage or a scene with no app sound of
  its own, the end card, a trailer's turns. It hurts under dense explanation, over an app that
  plays its own music, in a tutorial. The author decides per segment; a film without music is
  valid.
- The music is mixed from the timeline once, after the pieces are joined and before the single
  AAC encode, so it is inside the size budget; a piece has no music. `mix.py music
  <video.mp4> <timeline.json> <music> <out.mp4>` exists for a finished video, with the same
  runs, but it encodes the AAC once more.

## Long videos and several helpers

One storyboard and one `build` fit a video of a few minutes made by one person: `build`
encodes every piece again on each run (only the sentences and the scenes are cached), and the
whole story is one file. A long video of many segments, changed over several review rounds by
several helpers in parallel, needs more structure, or each round re-encodes everything and
the helpers overwrite each other's storyboard edits. Give every segment an `id` and build it
one segment at a time:

```bash
"$PY" "$S/build.py" piece "$SB" --draft --seg intro  # or --stale: every stale or missing piece
"$PY" "$S/build.py" status "$SB" --draft             # fresh / stale (why) / missing; --json
"$PY" "$S/build.py" assemble "$SB" --draft --stand-in outro   # quick copy for segment review
"$PY" "$S/build.py" parts "$SB" --draft --video <review video>  # the current pieces for the page's Disk view
"$PY" "$S/film_lint.py" "$SB" --base main         # findings before review; exit 1 errors, 2 usage
"$PY" "$S/build.py" piece "$SB" --stale              # the final pieces (no --draft)
"$PY" "$S/build.py" assemble "$SB"                   # the final film from fresh final pieces
```

`piece` keeps each piece in `<stem>_pieces/<id>/<draft|final>/` and rebuilds only the stage whose
inputs changed (take, picture, mix). `assemble` stops on a stale or missing piece and lists them;
`--stand-in <id>` puts a silent slate in its place. `piece` waits for another run's `tts/.lock`;
`voice`, `redo`, `draft`, `build` and `assemble` stop at once with exit 2 on a held lock, and
`status` and `frame` take no lock. `film_lint.py` writes nothing, takes no lock and calls no server;
it exits 0 without an error, 1 with one, 2 on usage, an invalid storyboard, a segment without
`id` or a missing tool. Show the draft to the owner segment by segment with `video-review`
(below). Before such a video starts, read
[build-and-storage.md](../../shared/reference/build-and-storage.md): one file per segment and
an order file, media and stems stored per segment, one take cache with approvals, build keys
per stage, a lint before review, and approving segments before the whole video. How to run the
rounds (the owner's pass, who reviews what, publishing a version):
[review-rounds.md](../../shared/reference/review-rounds.md).

## Review with video-review

`build`, `draft` and `assemble` write `<stem>.manifest.json` next to the video, after the video
and stems (`draft: true` for a draft). It lists the segments, the narration lines, the captions and
notes drawn over the picture, the music and the app sound, each with its times on the final
video and a `ref` to the storyboard entry that made it (`segments[3].say[1]`), plus the stems.
`build.py voice` deletes a stale manifest; `redo` and `frame` write none. A segment may carry
an optional `id` (letters, digits, `_`, `-`; unique, not `seg-<n>`, not `music`) so its
elements keep the same ids when segments move; without it the ids are `seg-<i>`.

To let the owner comment on the video element by element in a local page:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/video-review/scripts/serve.py" "$SB"
```

The comments land in `<stem>.review.json`. A version joined by `assemble` also opens in the
page's segment mode ("Parts"): the owner plays each piece alone, with the film's music cut to
the segment's time under it ("Music (film)"), listens to its takes and accepts it; the accepts land in the same file, and `build.py status` and `film_lint.py` read
them. After `piece`, `build.py parts` lets the page play the current pieces of every segment as
one film ("Disk") without a new version. Rebuild from the comments only when the owner asks in the chat, following the
`video-review` skill (it archives the old version first).

## Updating an approved video

Keep the storyboard and the voice cache, and change only the picture: record the clip again,
point `recs` at it, `build`. The voice is not regenerated, so an approved take does not
change. To grab one frame: `"$PY" "$S/build.py" frame <video> <sec> <out.png>`.

## Environment and safety

- **Record a local app only.** `record_source.cjs` refuses any URL but `http://localhost:*`,
  `http://127.0.0.1:*` and `file://` unless `--allow-remote`. `--serve` binds its own server to
  `127.0.0.1` and stops it at the end.
- **Use your own free ports.** With `--serve`, a port that already answers stops the recorder
  with exit 2: that server can be an orphan of a killed recording that serves another checkout,
  and the take would show the wrong version with no error. Pick another port, or pass
  `--port auto` for a free one (the recorder prints it; the take's JSON has it only inside
  `url`). Pass `--reuse-server` only when you mean to record the server that runs there; it then
  prints `(port N already answers: using it, --reuse-server)`. Without `--serve` the recorder
  records whatever answers on the port, so check it with `lsof -iTCP:<port> -sTCP:LISTEN` first.
  Never take or stop a port another person or session uses; stop processes by your own PID, not
  by port.
- **Stop only your own processes at the end** and check their ports are free.
- **Synthetic data only** in the frame: no real names, emails or records.
- Keep secrets out of the frame and out of logs; `tts.py` never prints a key or a token.
- Images you did not make from the product are illustrations: say so in the narration.

## Final check

- `check.py` says `OK`. Report its numbers: the source under the voice (median, worst), every
  pause, sync at the start and the end, the size.
- Read the contact sheet `<stem>.sheet.jpg` (12 frames) and the `.md`: what is said is shown
  at the same moment.
- Look at every frame that shows text, not only the sheet: old recordings can carry an old
  product name or label; record such a clip again. For short messages take 1 frame per second
  around the moment (`build.py frame`).
- Read `.said.txt`. A transcriber mishearing a name is usually the transcriber, not the voice;
  listen before you redo a line.
- Optional: a vision-model review of the mp4 and the sheet. One such reviewer was noisy (1 of 2
  looks raised a false blocker), so take 2 looks and keep only the findings both agree on.
- No error messages, no wrong-language UI strings, only synthetic data.
- `git status` is clean, and your own servers are stopped.

## Reference

- [reference/story.md](reference/story.md): structure, length, tone, narration, two narrators,
  pauses, voice first, checking what is said.
- [reference/editing.md](reference/editing.md): what the picture shows and when: words on screen,
  cuts on the phrase, film mode, payoffs, camera, short stories.
- [reference/sources.md](reference/sources.md): recording with sound, scripted input, scenes,
  stills, phone frame, fixing a recording, size.
- [shared/reference/audio-mix.md](../../shared/reference/audio-mix.md): ducking, music bed,
  music by scene, seams, PCM pieces, joins, the numeric check.
- [shared/reference/build-and-storage.md](../../shared/reference/build-and-storage.md) and
  [shared/reference/review-rounds.md](../../shared/reference/review-rounds.md): a long film of
  many segments over many review rounds.
- [shared/reference/tts.md](../../shared/reference/tts.md): backends, credentials, transports,
  style, stable pitch, rate limits, cut-off lines.
- [shared/reference/languages.md](../../shared/reference/languages.md): pronunciation,
  homographs, abbreviations, Bulgarian as the worked example.
