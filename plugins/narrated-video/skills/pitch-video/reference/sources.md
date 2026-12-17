# Picture sources: recordings with sound, scenes, stills, phone

Four kinds of segment make the picture: `slide`, `clip` (a recording), `scene` (HTML rendered
frame by frame) and `still` (an image you bring). Numbers come from one project's videos of a web
app ("the source" below), 1920×1080 30 fps, 2026-10, unless a line says otherwise.

## Recording with sound

`record_source.cjs` records a local page with its own sound.

```bash
node "$S/record_source.cjs" --url "/index.html?demo=1&seed=3" --serve <app dir> --port 8894 \
  --out "$W/rec/play.mp4" --secs 40 --warm 3 --probe "window.__state()" --probe-every 0.5
```

- **The server.** `--serve <dir>` starts a static server inside the recorder on
  `127.0.0.1:<port>` (listen backlog 128; the earlier `python3 -m http.server` listened with 5
  and dropped modules and images of a cold page load) and stops it at the end. A port that
  already answers stops the recorder with exit 2 unless `--reuse-server`; `--port auto` takes a
  free port and prints it (it is in the JSON only inside `url`). A `/path` URL goes to that
  port; without `--serve`, to whatever answers there.

- **Mode `cdp`** (the default, the only one with sound). The picture is a CDP screencast: JPEG
  q85 at `vw·dpr × vh·dpr` (1920×1080 from the default 960×540 at dpr 2), every frame stamped
  with its own time, turned into a constant `fps`. The source found it clearly sharper than
  Playwright `recordVideo` (about 1 Mbit/s VP8).
- **The audio tee.** An init script makes every `AudioContext` the page creates play to its
  speakers and to a recorder at the same time; `<audio>` and `<video>` elements are routed in
  on their first `play()`. Contexts created later join the recording live (standard Web Audio
  routing, not yet tried on a real page). The last line says
  `audio from N of M contexts` if some could not join, and `audio NONE` if the page made no
  sound at all. That is a warning, not an error: the file then has no audio stream (meta
  `"audio": false`, `--clap` `SKIPPED`), so the clip's bed is `none` and its silence is only a
  `WARN` in `check`.
- **A silent take is refused.** Sound that was captured but has a mean level under `--min-level`
  (default −60 dB) ends the run with exit 1 and `REFUSED: the take is silent: mean X dB …`; the mp4
  and its JSON stay for a look, but do not cut them. In one film the product started a second
  audio context before its own sound engine; another recording tool captured only the first one,
  and every take of that product came out at −91 dB while every other check passed. Find out where
  the sound went and record again; `--min-level off` records a page that is meant to be quiet.
  A level gate depends on the sound switches it was set with: a −45 dB gate tuned on takes with
  the app's music refused good takes once the music was off.
- **Sync.** The recorder starts about 50 ms late; the measured −50 ms is compensated, and the
  sound is passed through `aresample=async=1000:first_pts=0`. `--clap` checks it on your
  machine: a magenta frame and a 3 kHz beep at mid-recording, then
  `clap: picture X s · sound Y s · the sound is N ms late|early`.
- **The probe log.** `--probe "<js>"` is evaluated every `--probe-every` s into
  `rec/<name>.json` as `log: [{t, s}]`, `t` in seconds of the video. A clip segment finds its
  moment there: `"find": "s.level === 2", "n": 1` is the first time that turns true, and
  `"sync": 1` puts it `lead` s into sentence 1. If the app logs what it says (`s.say`), search
  on that for pauses; `film_lint.py` reads it too and reports a narration sentence over a line
  the app says as an error (with no `s.say` in any probe log it skips that check).
- `--actions '<json>'|@file`: clicks, keys (with `hold`), taps and `js` by second.
  `--storage '<json>'` sets localStorage before the page's scripts, e.g. a saved progress for a
  menu shot. `--touch` with a phone viewport such as `--vw 844 --vh 390` for a phone.
- **Mode `playwright`** (`--mode playwright`): `recordVideo`, no sound (the file has no audio
  stream, so the clip's bed is `none`), softer picture. Frame 0 is the moment the recording
  starts, and probe times count from it by wall clock, not by frame stamps. Use it only when
  the clip needs no sound.
- **At most 2 recordings at once.** A third Chrome running at the same time broke the timing
  of the others; the recorder holds one of two lock slots and a third one waits.
- Record 15–75 s per clip, from a clean state (a seed, a demo switch), so a clip can be
  recorded again and still match its `find`.

### Check every take

A take can be broken while the recorder reports nothing. The recorder checks only failed
requests and the contexts line of the points below; check them all by hand on every take
before you cut it:

- **Requests.** A failed request is a missing picture or sound in the frame. `errors` in
  `rec/<name>.json` holds page and console errors and, as `request: <METHOD> <url> → <reason>`,
  every failed request (`net::…`, also `net::ERR_ABORTED` of a media request the page
  cancelled) and every same-origin response with HTTP status 400 or more, each once. Request
  lines take at most 10 of the 20 places (the tenth is `request: +N more failed requests`
  when there were more); page errors fill the rest. Same origin is the first URL's or, after
  a redirect, the page's current one, and the main page's own document counts from any
  origin; other requests to another origin count only when they fail outright, not by status. Still look at the frames and listen: a file that
  loaded can be the wrong one, and in one project the picture broke with nothing in `errors`.
- **Sound against the app's own marks.** When the app logs when it starts a sound (in the
  probe log, for example), find the sound's onset near each mark. One take had its sound
  2.5 s late and no error; when an onset is clearly off its mark, record again.
- **Holes.** The recorder fills gaps in the captured sound with silence before it encodes
  (`aresample=async`), so its own MP4 has no packet gaps even when sound is missing: listen
  for silent stretches where the app should sound, and compare them with the app's sound
  marks. A quiet page gave a recording whose sound covered only 70 % of the piece. A packet
  count finds holes only in a foreign recording, before you fix it (see Fixing a recording):
  list the packet times
  (`ffprobe -select_streams a:0 -show_entries packet=pts_time,duration_time -of csv=p=0 in.mp4`)
  and count the gaps over 30 ms between one packet's end and the next one's start.
- **Every sound source.** The recorder prints `WARNING: audio from N of M contexts` when a
  context could not join; even without that line, in one project a page's second
  `AudioContext` was missing from the recording. Listen for each source the scene should have.
- **The start.** A recording can be silent until the audio capture starts (one tool's takes were
  silent for their first 27 s). The summary line says when the audio starts; never place a segment
  before that point.
- **Every expected line.** Preload every sound a scripted take needs and give the take headroom: a
  slow dev server lost a voice line the page waited 2.5 s for, and the take grew from 46 to 56 s
  once the bot preloaded the 17 lines. Check each expected line in the take's own log; do not
  assume it played.
- **A remote API.** A local proxy followed a login redirect and answered 200 with an HTML login
  page; the app then showed its "could not load" message in the take. Check that every API answer
  has the expected type and shape, not only the status.
- **What was recorded.** `rec/<name>.json` keeps the URL (with the seed when the URL carries
  it) but not the served tree's revision or the app's sound switches. Write those down next to
  the clip yourself, in a file of your own (the recorder rewrites its JSON on every take): a
  clip whose app has changed since cannot otherwise be recorded again the same way.

### A page that does not repaint

A DOM page that changes nothing on screen gives the screencast no frames; with fewer than 2
frames the recorder stops with exit 1 and says to use `--pulse`. `--pulse` adds a nearly
invisible 2 px element that moves every `requestAnimationFrame`, so frames keep coming.

### Scripted input

- Synthetic `PointerEvent`s have no `getCoalescedEvents`, so a drawing canvas that reads it
  drew only dots. Define it on the event in the `js` action:
  `Object.defineProperty(e, "getCoalescedEvents", {value: () => [e]})`.
- A scripted player is a `js` action that calls the app's own test hooks; it is steadier than
  clicks by coordinates.
- **A `js` action must not return a promise.** The recorder awaits each action inside the loop
  that also samples the probe, so a bot written as `(async () => { … })()` stopped the loop for its
  whole run: one probe row at the end, every later action late. Wrap it so nothing is returned:
  `(() => { (async () => { … })(); })()`.
- **The probe samples every `--probe-every` s** (0.5 by default): a state shorter than about
  0.6 s is missed. A state the cut relies on must hold for at least two intervals.
- **Mute an unwanted app line at volume 0**, never by skipping it: a stub made the next line start
  at once and shifted the scene by 3 s. Log the muted line so an overlap check counts only lines
  that sound.
- **Staging for the camera lives in the bot**, never in the product: placing a character, filling
  the background, an emotion on a face, an idle companion. Put the product's state back to what
  its logic expects before that logic continues.
- **A film-only line** (the user's choice said aloud where the product has no voice for it) plays
  through the product's own sound path, so the mix and the overlap check treat it like any app line.
  Keep a file next to it with the text, the stressed text, the voice, the model, the style and the
  take chosen; a reviewer could not check one that had only three wavs.
- **A product bug found while recording** (a missing voice line, say) is patched for the
  take only, in an init script that proves it ran, and filed as a product bug. The film task never
  fixes the product.
- **Camera placement as data**: give the bot its shots as JSON and scout them with probe takes of
  1.5 s before a full take, which costs minutes and a record slot.

### Gaze in a dialogue take

The rule is in [editing.md](editing.md#camera-and-cutting): balanced gaze, mostly at whoever speaks
or acts, never a stare locked on one person. Products rarely get it right on their own (an idle clip
keeps a seated character's head bowed; a "look at whoever talks" helper swings the hero's head on
every line), and a hard per-frame lock looked unnatural and overrode a character's cheer. In the bot:

- Steer the head as a soft, weighted blend towards a target, not a lock: the target follows the gaze
  plan (the speaker, the one acting, the next one in the action), the turn is eased over a few tenths
  of a second, and the weight drops for short natural glances away.
- Aim at the other character's **head**, as a world point: a seated or short character needs a
  height offset (about +0.25 m for a seated one in one product). One bot passed coordinates relative
  to the character to a look function that wanted a world point, and the head pointed elsewhere.
- Damp the product's own talk glances where they make a head bob on every line, but let its idle and
  celebration animations play: release the blend (weight 0) while a cheer, a reaction or a mission
  animation runs.
- Cap a downward head pitch (about 0.3 rad in one product) and let the eyes do the rest, or a
  character that looks at something on the ground reads as staring at the floor.
- Make the bot report what it did, as errors in the take's `errors` (`console.error`): an aim that
  never ran ("look never applied"), and an aim that was active while the product played a
  celebration or idle animation it should have let through.
- Check the faces on frames every 0.5 s through each dialogue before the owner sees the cut: no long
  drift away, no fixed stare, and the cheers still there.

### Film mode

A product film shows the task, not the product's chrome ([editing.md](editing.md#product-footage-in-film-mode)).
Hide the chrome at record time with one stylesheet a `js` action (or an init script of your own
recording tool) injects, never by changing the product:

- `display: none` for what goes. An element a bot still clicks needs care: `visibility: hidden`
  keeps its layout and still takes a click from script (`element.click()`, the product's own test
  hook), but not a Playwright click by selector or a click at its coordinates; for those use
  `opacity: 0`.
- The product's own `!important` rules win over a plain selector: raise the selector's weight (one
  film doubled the id).
- Key the rules by page. One class name meant a speaking indicator on one page and the sound switch
  on another.
- Demo or bot modes often switch off the tutorials, cues and UI the film wants to show: drive the
  real input instead.

### Full detail

Record at the best render quality: anti-aliasing on, and every performance shortcut off (level of
detail, culling, impostors, reduced shadows). Distant trees without trunks and faceless passers-by
showed up once the film camera rose above the player: level of detail keyed on the player, not on
the camera. Look at the far background on a frame at 1:1 before the round.

### Cutting a take

- Cut points are expressions over the take's own log (a bot mark, a line's start or end, plus air),
  never fixed seconds, so a new take of the same script cuts itself again.
- Several shots from one take: check that no app line crosses a cut (a line within 0.25 s of a cut
  is a finding) and cut the sound on the same frame edges, with 8–12 ms fades. That is done by
  hand; the plugin has no cut tool.

### Before recording: the served tree has every asset

A new sound or voice file that never reached the served folder plays as silence in the
recording, and nothing fails. In the source, new untracked files were left out of a commit, so
the checkout that was served lacked them and a line was silent on the recording. Before you
record, check that every asset the clip needs is in the folder `--serve` points at (for a git
checkout: `git status` shows no untracked asset files), and listen to the recording. Today a
file the page requests from its own origin and does not find is a 404 in the take's `errors`;
a sound the app never requests (the code that loads it is missing too) still fails nowhere,
and an empty `errors` never proves the sound is heard.

## Fixing a recording

- **Gaps in the sound.** A recording whose audio has gaps can give a piece whose sound is
  shorter than its picture; `build` stops with `segment i: sound X s ≠ picture Y s` when it
  sees that. It does not see every gap: each piece's sound is padded to its length, so a gap
  can pass as silence and only `check`'s holes or your ears find it. Fix every foreign file
  once before the build (`record_source.cjs` already does this to its own):
  ```bash
  ffmpeg -i rec/in.mp4 -c:v copy -af "aresample=async=1000:first_pts=0" -c:a aac rec/in_fix.mp4
  ```
- **No audio stream** (an mp4 without sound): `build` gives it silence (`anullsrc`) and the
  timeline marks the segment `bed: none`, so its silence is a `WARN` in `check`, not a failure.
- **Navigation stopped the sound** in one clip: take the sound from another recording of the
  same moment, `ffmpeg -i rec/a.mp4 -i rec/b.mp4 -map 0:v -map 1:a -c copy -shortest rec/a_snd.mp4`.
- **An old product name** in an old recording: record it again; see the final check.

## Motion scenes

A scene is an HTML page rendered **frame by frame**: a realtime capture of a heavy animated
scene dropped frames, a frame-by-frame render was smooth and exact.

- The page sets `window.__seek = (t) => …` (draw the exact state at `t` seconds; may return a
  Promise) and `window.__ready = true` once its fonts and images are in. A canvas drawn from a
  `requestAnimationFrame` loop must also draw inside `__seek`.
- Any animation library works. With GSAP: one paused timeline per scene and
  `window.__seek = t => tl.seek(t, false)`. `examples/scene.example.html` uses no library.
- `build` renders it for exactly the segment's length D: frames `k = 0 … round(D·fps)−1` at
  scene time `start + k/fps`, a silent audio track added. `start` skips the scene's own intro.
  Make the scene's timeline at least that long; past its end the page holds its last state.
- Rendered scenes are cached in `scenes-out/` by a hash of the html, every file in its folder,
  `query`, `start`, D, size and fps; any change renders it again. So give each scene its own
  folder: scenes that shared an image folder all went stale when one image was added (11 slides,
  4.5 minutes of rendering).
- **A scene loads only files inside its own folder.** `render_scene.cjs` aborts any request that is
  not `data:`, `blob:` or a file under the html's folder (symbolic links resolved), and a file there
  the scene cache skips (a dot name, a `*.lock`, a `tts/`, `scenes-out/`, `*_pieces/`, `*_work/` or
  `*.review/` folder, the storyboard's own outputs such as `<stem>.sheet.jpg`), and notes every local file that is missing; any of these fails the render
  with exit 1. The render writes a temporary file and moves it over the output only when it is
  whole, so a failure leaves an earlier output as it was. A library or a font from the internet, or a file from `../`,
  could change with no new render, since only the folder is hashed: copy it next to the html.
- **Seed every random choice** in a scene (from the segment id): faces that entered in random order
  made every rebuild differ, and the "changed since" badge lit up with nothing changed.
- Time a scene's reveals from the narration plan, not by hand: read the sentence times of its
  segment from `<stem>.timeline.json` and re-time the scene after every new take. The plugin does not
  hand the times to the page.
- Preview one by hand:
  `node "$S/render_scene.cjs" scenes/title.html "$W/title-preview.mp4" --secs 6 --fps 30`.
- Time the scenes to the voice draft (`build.py voice`), not the other way round.

## Stills

`{"still": {"file": "img/x.jpg", "fit": "cover"}}`: a jpg, png or webp, scaled to the frame.
`"fit": "contain"` keeps the whole image and fills the rest with a blurred copy (`"bg": "blur"`)
or `theme.paper`. `"frame": "auto"` uses the phone composition (the whole image over a
blurred, darkened copy; see Phone) only for a source narrower than the frame. A panorama or
wider image follows `fit`; with `fit: "contain"` the whole image is visible. `"frame": "phone"` forces the
composition, `"frame": "full"` disables it.

Image generation is not part of this skill; bring the images. What worked in the source:
images generated **from real frames of the app**, for things the app does not show yet (a room,
a map), used as stills or inside motion scenes. They looked like the product
because they started from it. When such an image is not the real product, the narration says
it is an illustration.

## Phone

An upright phone recording in a 16:9 frame is tiny. `"frame": "phone"` on a clip or still
scales the whole picture to fit inside the frame, centred over the same picture scaled to cover
the frame, blurred (`boxblur=20:2`) and darkened 30 %. An upright phone fills the full output
height; a source wider than the frame (a phone lying down) fills the width instead, with the
blurred copy above and below, so nothing at its edges is cropped. `"frame": "auto"` (the
default) does this only for a source narrower than the frame (its aspect more than 0.08 under
the output's); a wider source follows `fit` (a still) or is letterboxed on black (a clip).
A clip only slightly narrower than the output (within that 0.08) keeps `auto` out of the phone
composition too and gets thin black bars at the sides; `"frame": "phone"` puts it on the
blurred copy instead. `"frame": "full"` disables it.

Record a phone in landscape with `--touch --vw 844 --vh 390` to show it lying down with its
controls, and set `"frame": "phone"` on its segments: 844×390 is wider than 16:9, so `auto`
leaves it letterboxed with black bars (about 96 px top and bottom at 1920×1080), while
`"phone"` fills the bars with the blurred copy.

## Size

- The source kept every video at **≤ 24 MiB** (its host took up to 25) with 2-pass H.264; live
  gameplay looked clean at about **0.5–1.2 Mbit/s** of video at 1920×1080 30 fps.
- `build` computes the video rate from the budget:
  `vK = floor(maxMB · 1048576 · 8 · 0.96 / total_s / 1000 − 128)` kbit/s (128 for the AAC).
  At 24 MiB that is about 945 kbit/s for 3 minutes, 516 for 5 minutes and 229 for 9 minutes;
  for a long trailer raise `maxMB` (or `--mb`) to stay in the clean range. Under 100 kbit/s it
  refuses (`budget too small for T s`).
- The source mixed its music after the build and needed `--mb 22` to leave room for it. The
  storyboard's `music` block mixes before the single encode, so the music is already inside
  the budget and that headroom is not needed.
