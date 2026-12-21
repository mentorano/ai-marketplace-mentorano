# narrated-video

Narrated videos of web apps and games with a synthetic voice-over. The plugin holds three
skills: `tutorial-video` for step-by-step tutorials, demos and walkthroughs, `pitch-video`
for concept, pitch, presentation, trailer and explainer videos, and `video-review` for
reviewing a video in a local web page with comments an agent can act on. The TTS scripts, the
audio mix, their reference and the review manifest writer live in `shared/`, so both video
skills use the same voice pipeline and write the same manifest.

With `tutorial-video` you make a tutorial or demo video of any web app. You write the
narration first. Gemini TTS speaks it. Playwright records the app and waits for each line to
finish, so the picture stays in sync with the voice. ffmpeg assembles the chapters, title
cards, subtitles and an optional teaser.

With `pitch-video` you make a 2–9 minute pitch, product presentation or trailer. The voice
comes first: you write the narration as a storyboard of segments, generate it and time it, and
then fit the picture to it. The segments are rendered slides, recordings of the app **with its
own sound**, motion scenes rendered frame by frame from HTML, and stills you bring. One or two
narrators speak in turns; captions and arrows are burned into the picture, synced to each
sentence. The app's sound is ducked under the voice by a measured amount and opened in the
narrator's pauses; music, off by default, plays only in the segments the storyboard marks.
Bulgarian narration is stress-marked (a bg-stress server, or the local bgmstress model of the
bgm-stress plugin) before every TTS request. Audio stays PCM
until one AAC encode, the video is fitted to a size budget with 2-pass H.264, and a numeric check and a
contact sheet close the loop.

With `video-review` the owner watches a video in a local page and leaves comments at a time,
a time range or a drawing on a paused frame. Any local video the browser plays works. A video
built by `pitch-video` or `tutorial-video` also shows the elements it is built from as lanes
(segments or chapters, narration lines, captions and notes, music, app sound), and each element
can get its own comment; a pitch also lets the owner mute the voice, the music or the app
sound. "⧉ Detach video" moves the video, with its sound, to its own window that goes full
screen on a second monitor, while the main page keeps the timeline and comments. The comments go into one JSON file next to the video. When the owner asks in the chat, the agent
reads the open comments, changes the build inputs, rebuilds the video as a new version and
marks what it addressed; the page then shows the new version next to the old comments.

The two video skills differ by design: a tutorial keeps one style and no subtitles burned into the
picture; a pitch burns captions in and may use two narrators.

The plugin carries what several narrated demo videos taught about Gemini TTS: how to keep the
pitch and tempo stable across lines, keep the style from being read aloud, fix mispronounced
words, catch cut-off lines and stay under the rate limit; and what about a dozen narrated
pitch and trailer videos of a web game taught about ducking the app's sound, music beds,
audio-video sync, length and tone. The measured numbers are kept, with the conditions they
were measured under.

Status: the Vertex AI path was verified end to end on 2026-10-23. With an API key, `tts.py`
speaks through the Gemini Interactions API by default (`--gemini-transport interactions`). `--gemini-transport generate` sends the Vertex request, without its cost labels, to `:generateContent` instead. Both are
unit-tested; neither has been run live with this plugin yet. The Interactions request carries no temperature or seed, so on that transport
pitch stability rests on the takes picked by pitch (`--takes`).

## Install

```bash
/plugin marketplace add mentorano/ai-marketplace-mentorano
/plugin install narrated-video@ai-marketplace-mentorano
/plugin install bgm-stress@ai-marketplace-mentorano   # only for Bulgarian narration
```

The skill `tutorial-video` loads when you ask for a tutorial, demo or walkthrough video of a
web app, or to re-voice one. The skill `pitch-video` loads when you ask for a concept, pitch,
presentation, game demo, trailer or explainer video with a voice-over, two narrators, a music
bed or burned-in captions. The skill `video-review` loads when you ask to review or comment on
a video in a local page, to act on the comments, or to rebuild a narrated video from them.

## Requirements

- Python 3.10+ with `numpy`; `google-auth[requests]` only for Vertex AI
  (`shared/scripts/requirements.txt`).
- Node 18+ and Playwright with Chromium, installed in a folder of your choice and pointed to
  by `PLAYWRIGHT_DIR`.
- `ffmpeg` and `ffprobe` on `PATH`. `drawtext` is not needed; cards are PNGs. `pitch-video`
  also uses `libx264`, `ebur128`, `silencedetect`, `loudnorm` and `xstack`.
- For Bulgarian narration, for lines not yet in the local stress cache, one of: a bg-stress
  server set by `BG_STRESS_URL`; the `bg-stress` plugin; or the `bgm-stress` plugin, which runs the
  public bgmstress model on the CPU through `uv` (no server, no key). They are tried in that order;
  where a plugin is looked for and which key a server gets is in
  [languages.md](shared/reference/languages.md#automatic-stress). The bg-stress
  server and plugin are private, so bgm-stress is the one to install. `--no-stress` (or
  `"stress": false`) builds without any, with a
  warning.
- A web app running locally. Recording refuses non-local addresses unless `ALLOW_REMOTE=1`
  (`tutorial-video`) or `--allow-remote` (`pitch-video`).

## Credentials

`tts.py` and `transcribe.py` pick the backend with `--backend auto` (the default):
`GEMINI_API_KEY` set selects the Gemini API, otherwise Vertex AI.

### Gemini API key

```bash
export GEMINI_API_KEY=<your key>
```

The key goes only in the `x-goog-api-key` header to `generativelanguage.googleapis.com`. It is
never put in a URL and never logged.

### Vertex AI

```bash
unset GEMINI_API_KEY
export GOOGLE_CLOUD_PROJECT=<your project id>
export GOOGLE_APPLICATION_CREDENTIALS=<path to a service account key file>
```

The location defaults to `global` (`--location` changes it); `gemini-3.8-flash-tts` is not in
`us-central1`. Without `GOOGLE_APPLICATION_CREDENTIALS`, Application Default Credentials are
used (`gcloud auth application-default login`). A service account key is preferred: an
expired user ADC breaks TTS in the middle of a batch. The account needs permission to call
Vertex AI models in the project.

Every Vertex request carries cost labels, so the Cloud Billing report of your project can split the spend: `app` (the
git repository you run in), `feature` (`narrated-video`), `env` (`dev`) and `user` (your login name on the computer).
See [tts.md](shared/reference/tts.md#cost-labels-vertex-ai).

Check before you generate anything; the check prints the credential type, never a key or a
token:

```bash
uv run --with numpy --with 'google-auth[requests]' shared/scripts/tts.py --check-credentials
```

For the Gemini API key alone, `--with numpy` is enough.

## Quick start

The example records a small local page in `skills/tutorial-video/examples/`. Paths below are
relative to this plugin folder; inside Claude Code the skill uses `${CLAUDE_PLUGIN_ROOT}`.
`S` holds the recording and assembly scripts, `T` the shared TTS scripts.

```bash
export S=skills/tutorial-video/scripts
export T=shared/scripts
export VIDEO_DIR=/tmp/tutorial-video-demo
mkdir -p "$VIDEO_DIR"
cp skills/tutorial-video/examples/beats.example.json "$VIDEO_DIR/beats.json"
cp skills/tutorial-video/examples/chapters.example.cjs "$VIDEO_DIR/chapters.cjs"

python3 -m venv "$VIDEO_DIR/.venv" && "$VIDEO_DIR/.venv/bin/pip" install -r "$T/requirements.txt"
export PY="$VIDEO_DIR/.venv/bin/python"
npm install --prefix "$VIDEO_DIR/.node" playwright && npx --prefix "$VIDEO_DIR/.node" playwright install chromium
export PLAYWRIGHT_DIR="$VIDEO_DIR/.node"

python3 "$S/assemble.py" check
python3 "$S/assemble.py" texts
"$PY" "$T/tts.py" --check-credentials
xargs -r -P 3 -n 1 sh -c '"$PY" "$T/tts.py" "$VIDEO_DIR/audio/txt/$1.txt" "$VIDEO_DIR/audio/$1.wav" > "$VIDEO_DIR/audio/$1.log" 2>&1' _ < "$VIDEO_DIR/audio/long.lst"
xargs -r -P 1 -n 1 sh -c '"$PY" "$T/tts.py" "$VIDEO_DIR/audio/txt/$1.txt" "$VIDEO_DIR/audio/$1.wav" > "$VIDEO_DIR/audio/$1.log" 2>&1' _ < "$VIDEO_DIR/audio/short.lst"

export APP_BASE="file://$PWD/skills/tutorial-video/examples/demo-page.html"
for c in c1 c2 c3; do node "$S/record.cjs" $c && python3 "$S/sheet.py" $c || break; done
node "$S/cards.cjs"
python3 "$S/assemble.py"
```

With the default takes this example sends 52 TTS requests (4 long lines × 1 + 8 short lines × 6).
Add `--takes 2` to the short-line `tts.py` call while drafting to send 20.
`playwright install chromium` above puts the browser in the Playwright cache
(`~/Library/Caches/ms-playwright` on macOS, `~/.cache/ms-playwright` on Linux), not under the
`--prefix` folder; only the `playwright` package goes there.

The result is `$VIDEO_DIR/final/<name>-demo.mp4` with `final/subtitles.srt`, and the teaser.
Look at `raw/<chapter>/sheet.png` after each chapter. The chapter ids come from the example
`beats.json`; check them there if you change it.

### Pitch video

The example storyboard uses two recordings of the small local page
`skills/pitch-video/examples/demo-game.html` (`play` and `menu`), the scene
`scene.example.html`, a still `img/photo.jpg` and a music file `music/bed.wav`. Every path
in a storyboard is relative to the storyboard's folder, and every output lands next to it.

```bash
export S=skills/pitch-video/scripts
export SH=shared/scripts
export W=/tmp/pitch-video-demo
mkdir -p "$W"
cp skills/pitch-video/examples/storyboard.example.json "$W/pitch.json"
cp skills/pitch-video/examples/scene.example.html "$W/"
export SB="$W/pitch.json"

python3 -m venv "$W/.venv" && "$W/.venv/bin/pip" install -r "$SH/requirements.txt"
export PY="$W/.venv/bin/python"
npm install --prefix "$W/.node" playwright@1.64.1 && npx --prefix "$W/.node" playwright install chromium
export PLAYWRIGHT_DIR="$W/.node"

# a test picture and a test tone; put your own files there instead
mkdir -p "$W/img" "$W/music"
ffmpeg -v error -f lavfi -i testsrc2=s=1920x1080 -frames:v 1 "$W/img/photo.jpg"
ffmpeg -v error -f lavfi -i sine=frequency=220:duration=60 "$W/music/bed.wav"

python3 "$S/storyboard.py" "$SB" --no-media
"$PY" "$SH/tts.py" --check-credentials
"$PY" "$S/build.py" voice "$SB"
node "$S/record_source.cjs" --url "/demo-game.html?demo=1" --serve skills/pitch-video/examples --port 8894 \
  --out "$W/rec/play.mp4" --secs 45 --probe "window.__state()" --pulse
node "$S/record_source.cjs" --url /demo-game.html --serve skills/pitch-video/examples --port 8894 \
  --out "$W/rec/menu.mp4" --secs 15 --pulse
# (--serve refuses a port that already answers: pick another, or --port auto for a free one)
python3 "$S/storyboard.py" "$SB"
"$PY" "$S/build.py" draft "$SB"
"$PY" "$S/build.py" build "$SB"
"$PY" "$S/check.py" "$SB"
```

A long video with ids on every segment can also be built one segment at a time: `build.py piece
"$SB" --seg <id>` (or `--stale`) keeps each piece in `pitch_pieces/`, `build.py status "$SB"` says
which pieces are fresh, stale (and why) or missing, and `build.py assemble "$SB"` joins only fresh
pieces (`--draft` for the half-size review copy, `--stand-in <id>` for a silent slate in place of
one). `film_lint.py "$SB" --base <git ref>` lists the findings before a review (exit 1 on an
error). See [build-and-storage.md](shared/reference/build-and-storage.md#build-keys-per-stage).

For a real video, replace `$W/img/photo.jpg` and `$W/music/bed.wav` with your own files (or remove
the `still` segment, the `music` block and the title's `"music": true`). The second `storyboard.py` call, without
`--no-media`, names every
file that is still missing. `build.py voice` needs only the storyboard and the credentials;
listen to `pitch.voice.wav` and read `pitch.md` before you record. `?demo=1` makes the page
play itself, so `find: "s.level === 2"` has a moment to find. The result is `$W/pitch.mp4` with `pitch.sheet.jpg`, `pitch.md`,
`pitch.timeline.json`, `pitch.voice.wav`, `pitch.source.wav`, `pitch.music.wav` (with the
`music` block), and the check
ends with `OK` or `NOT OK: <reasons>`.

### Review a video

Every `build`, `draft` and `assemble` of `pitch-video` writes `<stem>.manifest.json`, and `assemble.py` of
`tutorial-video` writes `final/<name>-demo.manifest.json` (and the teaser's). `serve.py` takes
the video, the storyboard or the tutorial work folder, binds `127.0.0.1` only and opens the
page:

```bash
export R=skills/video-review/scripts
python3 "$R/serve.py" "$W/pitch.json"            # the pitch above, with lanes
python3 "$R/serve.py" "$VIDEO_DIR"               # the tutorial demo above, with lanes
python3 "$R/serve.py" /path/to/clip.mp4          # any local video, comments only
```

`--port` picks the port (default 8765; the next 10 are tried when it is taken), `--no-open`
skips opening the browser. Stop the server with Ctrl-C. The comments land in
`<stem>.review.json` next to the manifest or the video, frames in `<stem>.review/frames/`.
The agent reads them with:

```bash
python3 "$R/review.py" summary "$W/pitch.json"
```

`review.py archive`, `record` and `resolve` keep the old version and the comment status
across a rebuild, and `review.py diff <target> v3 v4` says what changed per segment between two
versions joined by `assemble`; the skill text has the flow. Such a version also opens in the
page's segment mode, where the owner plays each piece alone or all of them one after the other
("▶ All"), listens to its takes and accepts it. Since 0.8.0 a `<video stem>.parts.json` next to
the review video (the current piece of every segment, no film joined) adds a "Disk" source: change
one segment, write the file again, reload, and watch the whole video from its parts. Since 0.9.0
`build.py parts` writes that file for a pitch video. Since 0.9.1 the `?` key opens the keyboard
panel in both modes, grouped by playback, comments, timeline lanes and parts.

Since 0.9.2 the pitch story and the tutorial beats are self-reviewed with `utils:self-review`
against the owner's brief before any voice is generated: every point asked for is said, names and
numbers are right, and nothing is said that the app does not show.

Since 0.10.0 a Bulgarian line needs no server: when no bg-stress server and no bg-stress plugin are
set up, the stresses come from the bgm-stress plugin, which runs the public bgmstress model on the
CPU through `uv`. The stress cache records which source answered.

## What is in the plugin

| Path | What |
|---|---|
| `skills/tutorial-video/SKILL.md` | the tutorial flow, environment and safety, the final check |
| `skills/tutorial-video/reference/recording.md` | beats, chapters, recording, cards, assembly, re-voicing, subtitles, teaser, pitfalls |
| `skills/tutorial-video/scripts/` | `assemble.py`, `sheet.py`, `cut_silence.py`, `record.cjs`, `helpers.cjs`, `overlay.js`, `cards.cjs`, `package.json` |
| `skills/tutorial-video/examples/` | `beats.example.json`, `chapters.example.cjs`, `demo-page.html` |
| `skills/pitch-video/SKILL.md` | the pitch flow: storyboard, voice first, record, draft, build, check, fixing one line, long videos piece by piece (`piece`, `status`, `assemble`, the lint) |
| `skills/pitch-video/reference/story.md` | structure, length, tone, narration, two narrators, pauses, voice first |
| `skills/pitch-video/reference/sources.md` | recording with sound, checking a take, scripted input, film mode, cutting a take, scenes, stills, phone frame, size |
| `skills/pitch-video/reference/editing.md` | what the picture shows and when: every word on screen spoken, the cut on the phrase, film mode, payoffs, camera rules, short stories |
| `skills/pitch-video/scripts/` | `storyboard.py`, `build.py` (`voice`, `draft`, `build`, `redo`, `frame`, `piece`, `assemble`, `status`, `parts`), `check.py`, `film_lint.py` (the lint before review), `record_source.cjs`, `render_scene.cjs`, `slides.cjs`, `package.json` |
| `skills/pitch-video/examples/` | `storyboard.example.json`, `scene.example.html`, `demo-game.html` |
| `skills/video-review/SKILL.md` | starting the review page, segment review, the review file, `review.py`, regenerating a video from the comments |
| `skills/video-review/scripts/` | `serve.py` (the local server), `review.py` (the review store and its CLI: `summary`, `archive`, `record`, `resolve`, `diff`) |
| `skills/video-review/app/` | the web page: plain HTML, CSS and ES modules, no build step, works offline |
| `shared/reference/audio-mix.md` | ducking by measurement, music bed, music by scene in a long film, reused audio, seams, PCM pieces, joins, the numeric check |
| `shared/reference/tts.md` | backends, credentials, the request, style, stable pitch and tempo, rate limits, cut-off lines |
| `shared/reference/languages.md` | pronunciation and language tuning, Bulgarian as the worked example |
| `shared/reference/build-and-storage.md` | long films: one file per segment, media per segment, takes, stems, build keys, review per segment, lint; what the tools do today and what is kept by hand |
| `shared/reference/review-rounds.md` | the review rounds of a long film: where a round's time goes, the owner's pass, the segment as the review unit, reviewing from frames, publishing a version |
| `shared/scripts/` | `tts.py`, `transcribe.py`, `mix.py`, `bg_stress.py` with `stress_clients.py` and `stress_marks.py` (Bulgarian stress marks), `cost_labels.py` (the cost labels of a Vertex request), `review_manifest.py` (the review manifest format), `requirements.txt` |
| `shared/examples/` | `lexicon-bg.json` |

## Environment variables

| Env | Used by | Meaning |
|---|---|---|
| `VIDEO_DIR` | `tutorial-video` scripts | the work folder; required there (`pitch-video` takes the storyboard path instead) |
| `APP_BASE` | `record.cjs` | the app URL; local only unless `ALLOW_REMOTE=1` |
| `CHAPTERS` | `record.cjs` | the chapters module; default `$VIDEO_DIR/chapters.cjs` |
| `PLAYWRIGHT_DIR` | `.cjs` scripts | folder with `node_modules/playwright` |
| `CHROME` | `record_source.cjs` | a system Chrome to record with instead of Playwright's Chromium (same as `--chrome`) |
| `RECORDED_AUDIO_DIR` | `assemble.py` | audio the footage was shot with; default `$VIDEO_DIR/audio-recorded`; a relative path is taken under `VIDEO_DIR` |
| `GEMINI_API_KEY` | `tts.py`, `transcribe.py` | Gemini API backend |
| `GOOGLE_APPLICATION_CREDENTIALS`, `GOOGLE_CLOUD_PROJECT` | `tts.py`, `transcribe.py` | Vertex AI backend |
| `ALLOW_REMOTE` | `record.cjs` | `1` lets the recorder open a non-local address |
| `BGM_STRESS_CLIENT` | `tts.py`, `build.py` | path to the bgm-stress plugin's `stress.py`, when the plugin is not installed |
| `BGM_STRESS_PYTHON` | bgm-stress `stress.py` | a Python that has `bgmstress` installed, instead of `uv` |
| `BG_STRESS_URL`, `BG_STRESS_API_KEY`, `BG_STRESS_CLIENT` | `tts.py`, `build.py` | a bg-stress server and its key, or the path to its client |
