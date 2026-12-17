# Recording and assembly

These lessons come from several demo videos of a web app. They hold for
any web app.

## The idea

The voice leads and the picture follows. Write the lines, generate the audio, then record. The
recording waits for each line, so the sync comes from the recording, not from editing. A change
of narration means new audio and, at most, a new assembly (see re-voicing below).

## Work directory

Outputs and default inputs live under `VIDEO_DIR`. `VIDEO_DIR` is not a sandbox: `tts.py` and
`transcribe.py` use the paths you pass, and `CHAPTERS` or an absolute `RECORDED_AUDIO_DIR` may
point elsewhere (a relative one is taken under `VIDEO_DIR`). Only `cut_silence.py` takes paths
relative to `VIDEO_DIR` and refuses any path outside it.

```
beats.json  chapters.cjs
audio/txt/<id>.txt  audio/<id>.wav  audio/<id>.log  audio/short.lst  audio/long.lst
audio-recorded/            audio the footage was shot with (re-voicing)
raw/<chapter>/timeline.json  raw/<chapter>/sheet.png  raw/<chapter>/error.png
cards/<id>.png  final/  work/
```

## beats.json

- Required: `name`; `chapters` (not empty); per chapter `id`, `title`, `beats` (not empty);
  per beat `id`, `text`. Optional: `language` (default `en-US`), `video` (`width`, `height`,
  `fps`; default 1280, 720, 30), `brand`, `zoom_target`, chapter `subtitle`, `card`,
  `caption_top`, `caption_left`, beat `say`, `teaser`, `teaser_card`.
- `language` is one tag for the whole film; there is no per-beat language. A line in another
  language is voiced on its own with its own `--language` tag (SKILL.md, step 5).
- `name`, chapter ids and beat ids are safe filename stems: `^[A-Za-z0-9][A-Za-z0-9_-]*$`.
  Ids are unique across chapters, beats and teaser lines. No chapter is called `teaser`; that
  id belongs to the teaser card. Scripts find audio by id, not by a filename prefix.
- `brand` sets the card colours, `footer` and `part_label` (the word before the chapter
  number on a card). `zoom_target` is the element `zoom` scales; it falls back to `body` when
  the selector matches nothing.
- `python3 "$S/assemble.py" check` is the one validator. `record.cjs`, `cards.cjs` and
  `assemble.py` run it before they start.

## Chapters and cards

- The first beat of a chapter is its title line and plays over its title card. A chapter with
  one beat (an intro or an end) is a card only and needs no recording.
- **A title card only when the screen changes.** A card followed by a return to the same
  screen annoys viewers. Chapters on the same screen get `card: false`: the title and subtitle
  show as an in-page caption, top centre, while the first beat plays, and the demo goes on.
  `caption_top` (pixels from the top, default 236) and `caption_left` (pixels to the caption's
  centre, default the middle) move it off something it covers. Such a chapter records its
  first beat too.
- Cards are HTML rendered to PNG with Playwright (`cards.cjs`). Many ffmpeg builds have no
  `drawtext`, so never draw text with ffmpeg. A title like `3. Sharing a list` becomes the
  number `3` and the title `Sharing a list`.

## The chapters module

The chapters are a module of the video, not of the plugin. `CHAPTERS` points at it (default
`$VIDEO_DIR/chapters.cjs`):

```js
module.exports = (h) => ({
  hooks: {
    async setupContext(ctx) {},   // routes, init scripts, extra logins
    async login(page, ctx) {},    // runs once per chapter context
    expectedErrors: [/409 .*\/autosave/],
  },
  chapters: {
    async c1() { /* setup off camera */ return async () => {
      await h.beat('c1a', async () => { await h.click(h.page.getByRole('button', {name: 'Add'})) })
    } },
    async prep() { return async () => {} },
  },
})
```

- A chapter function does its setup off camera and returns the body that is recorded.
- **An off-camera prep chapter** returns `async () => {}` and is not in `beats.json`. It
  brings the app to the state the next chapter needs, without showing how.
- `h` has `page`, `rt`, `sleep`, `fs`, `path`, `DIALOG`, `findText`, `center`, `move`, `click`,
  `typeSlow`, `spot`, `spotRect`, `union`, `zoom`, `beat`, `selectText`, `textRect`,
  `pasteHtml`, `selectOption`, `pressKey`, `dragTo`.
- `h.rt` has `BASE` and `DIR` from the start. While a chapter runs it also has `browser`,
  `hooks` and `newContext(options)`. `newContext` opens another context with the same
  viewport and locale and runs `hooks.setupContext`, but it does not log in.
- `expectedErrors` lists errors that are part of the story (for example a conflict answer in
  a chapter about conflicts). Everything else fails the chapter.

## Recording a chapter

- **One fresh browser context per chapter**, with `recordVideo` at the video size. The
  chapter's setup (open panels, scroll position, undo history) belongs to the chapter. Each
  context logs in itself, because cookies and storage are per context.
- `overlay.js` is added with `addInitScript`. It draws a cursor, a ripple on click, a
  spotlight with a dimmed backdrop, the in-page caption and a smooth zoom of `zoom_target`.
  The cursor and the spotlight hang on `<html>`, not on `body`, so they do not scale with the
  zoom.
- **`beat(id, fn)`** records the start time `t`, runs the actions, then waits until the end
  of the line's audio plus 0.9 s. It also records `done`, so assembly never cuts a chapter
  before its actions finish. A beat without audio throws `no audio for <id>`.
- `timeline.json` is `{video, end, complete, beats: [{id, t, done}], errors: [...]}`.
  `complete` is true only when the body returned without an exception and every beat is
  done. Errors are page errors, console errors and HTTP responses of 400 or more, minus
  `expectedErrors`. A failed chapter still writes the file, with `complete: false`, plus
  `error.png`, and exits 1.
- **Recording order keeps counters right.** A chapter that changes counts shown on screen
  (publishing, deleting) is recorded after the chapters that show those counts. Otherwise
  reseed before you record them again; numbers that contradict the narration confuse viewers.
- **A chapter that adds something removes the leftovers of the previous attempt first**, in
  its setup. Otherwise every retry piles up another copy.
- **Look at the contact sheet after every chapter** (`sheet.py <chapter>`: 2 frames per beat
  at 30 % and 90 % of its audio). Fix a chapter before you record the next one. Record in a
  loop that stops at the first failure and keeps one log per chapter.

## Exploring the UI

- Before you write the narration, open every page the video shows with a short Playwright
  script. Save a screenshot and `document.body.innerText` of each. Write the lines from what
  is really there.
- Take labels from the app's code (`aria-label`, `label=`), so selectors and narration use the
  real words.
- **Block writes while you explore and debug.** A failed attempt at a chapter that creates
  something leaves a half-made record behind. Explore with a context that aborts every request
  except GET:
  ```js
  await ctx.route('**/*', (r) => r.request().method() === 'GET' ? r.continue() : r.abort())
  ```
  List every record a real attempt created in your report.

## Things a recording cannot show directly

- **The system print dialog cannot be recorded.** Render the page to PDF instead
  (`page.emulateMedia({media: 'print'})`, then `page.pdf({preferCSSPageSize: true})`), turn
  the pages into images (`pdftoppm -r 70 -png`), and show them as an overlay in the page. The
  narration must not claim it is the browser's own dialog. Print in a context with blocked
  writes.
- **A second user** (a colleague who edits at the same time) runs in a separate browser
  context with its own login, cookies and storage. Open it with `h.rt.newContext()` and log it
  in yourself, for example with `h.rt.hooks.login(page, ctx)`. It acts off camera while the recorded
  context shows the result.
- **Hardware the app needs** (a camera, a microphone) can be faked with an init script; for
  example replace `getUserMedia` with a canvas stream. Local stage pages can be served with
  `ctx.route` from `setupContext`.
- **Synthetic data only.** Seed a local database with made-up names, numbers and documents.
  A document on screen is a generated image marked as a sample. Never record over real
  data, and never show a list that holds real names.
- **Act at the step that cannot be undone last.** If a step locks what you film, film it before
  that step.

## AI features on camera

- An AI feature answers differently between takes. A line that names a specific AI outcome
  only goes with the take where that outcome happened. For a retry, use generic narration
  ("if a suggestion is wrong, untick it") and act only on what came this time.
- Never reject a correct AI suggestion on camera to show the reject button; it confuses
  viewers. If no wrong suggestion comes, put something misleading in the input and try again,
  or change the narration.
- **Do not wait a fixed time for a slow answer.** The line "wait a few seconds" plays while
  the action waits for the result with `waitFor({timeout: 90000})`. Afterwards
  `cut_silence.py` trims silences over 6 s. (AI answers took 5–25 s in one app.)

## Assembly

- `assemble.py` builds the chapters in `beats.json` order. It places each line with `adelay`
  at its recorded `t`, mixes with `amix=normalize=0`, and writes `final/<name>-demo.mp4` and
  `final/subtitles.srt`, plus the teaser when there is one. It reads size and fps from
  `beats.json`. It prints `CHAPTER <start> <dur> <title>` lines for a chapter list.
- It refuses (exit 2, naming the chapter) a recorded chapter whose `timeline.json` is missing,
  not `complete`, lacks a beat played over the recording, or has such a beat without `done`.
  The beats played over the recording are all beats of a `card: false` chapter, and all but
  the first of a chapter with a card. A card-only chapter has none and needs no timeline.
- **No black frames at the joins.** `fade=in` makes its first frame fully black, so the input
  is shifted one frame early (`setpts=PTS+1/<fps>/TB,fade=in…,setpts=PTS-STARTPTS`), and the
  fade-out ends one frame after the end. The input must already be at the target fps. The
  concat is trimmed to the total length, because rounded segment ends leave frames past the
  fade-out.
- **Loudness:** each final mp4 gets
  `-af loudnorm=I=-16:TP=-1.5:LRA=11 -ar 48000 -c:a aac -b:a 128k -c:v copy`. Without
  `-ar 48000` loudnorm upsamples to 192 kHz and the AAC comes out at 96 kHz. Check with
  `ebur128`; the target is about -16 LUFS (measured -16.3 and -16.5 on two videos).
- Encoding: libx264 crf 20, AAC 128k 48 kHz mono, concat with `-c copy` and `+faststart`.

## Re-voicing without re-recording

1. Copy the audio the footage was shot with to `audio-recorded/` (or `RECORDED_AUDIO_DIR`; a relative path is taken under `VIDEO_DIR`, an empty one means `VIDEO_DIR` itself).
   Set the folder once, so every command below uses the one `assemble.py` reads:
   `OLD="${RECORDED_AUDIO_DIR-audio-recorded}"; case "$OLD" in /*) ;; *) OLD="$VIDEO_DIR/$OLD" ;; esac`.
   Create the folder first and never overwrite: `mkdir -p "$OLD" && cp -n "$VIDEO_DIR"/audio/*.wav "$OLD/"`.
2. Generate the new audio in `audio/`.
3. Run `assemble.py`. `retimed()` cuts the recording at every beat start. Where a new line is
   longer than the old one, it freezes the last frame (`tpad=stop_mode=clone`). The freeze
   falls in the pause after the action, so it is hardly visible.

A chapter you record again with the new audio needs that audio in `audio-recorded/` (or
`RECORDED_AUDIO_DIR`). `cp -n` keeps the old files, so overwrite that chapter's beats, by id,
with `$OLD` set as in step 1:
`for i in c2a c2b c2c; do cp "$VIDEO_DIR/audio/$i.wav" "$OLD/$i.wav"; done`.
Only the chapter's last line reads the old length. Every other line is cut where the next beat
starts in the recording, whatever is in that folder. The last line has no next beat, so its cut
ends at `min(end - 0.2, max(t + old + 2.2, done + 0.8))`, where `t` is the line's start,
`old` its length in that folder, `done` the end of its action and `end` the end of the
recording. The picture must last to `t + new + 1.5`. Without the copy, a new last line up to
about 0.7 s longer than the old one does not freeze. Up to 2.2 s longer, the freeze falls in the
pause after the line. Longer still, and when the action ended before `t + new - 0.8`, the line
itself ends on a frozen frame. Copy all the chapter's ids anyway, so the folder matches the
footage.

## Subtitles

- No subtitles burned into the picture. Ship separate files: `final/subtitles.srt` and
  `final/<name>-teaser.srt`.
- Subtitles split per sentence, are timed by each sentence's share of the characters, and wrap
  at 44 characters.
- For a web page, WebVTT is the srt with a `WEBVTT` header and `,` replaced by `.` only in the
  timestamps.

## Teaser

- The first line plays over `teaser_card`, the last over the last chapter's card, and each
  line between plays over a recording: `clip: {chapter, beat, shift}` starts at that beat's
  start plus `shift` seconds. The clip must point at a recorded beat, not a card-only chapter.
- The teaser needs at least 2 lines, `teaser_card.title`, and a card on the last chapter.
- About 1 minute works.

## Long waits

`cut_silence.py <in.mp4> <in.srt> <out.mp4> <out.srt> [--min 6] [--keep-before 2.5] [--keep-after 2.0]`
takes paths relative to `VIDEO_DIR` and refuses paths outside it. It cuts the middle of every silence longer than `--min` seconds (`silencedetect=n=-40dB`), keeps
2.5 s before and 2.0 s after, and shifts the subtitle times. It seeks after `-i`, because a
seek before `-i` gave wrong segment lengths, and it keeps the input fps. Subtract its cuts
from the `CHAPTER` times.

## Audience and length

- Write for the real viewers. For non-technical viewers: short sentences, plain domain words
  instead of jargon or English loan words, a normal conversational pace (not slow), and a
  spotlight and zoom on the element being talked about.
- A main video of 6–7 minutes and a teaser of about 1 minute, at 720p, worked for a walkthrough
  of one section of an app.
- Show the right way to work, not a workaround. If the feature the video must show does not
  work yet, stop and fix it first.
- No admin screens unless the video is about them.

## Sharing and the demo page

- A demo page lists the chapters with times from the `CHAPTER` lines (minus cuts). Check it:
  a click on a chapter jumps inside it, and the page has no sideways scroll at 390 px width.
- Poster image: `ffmpeg -ss <t> -i "$VIDEO_DIR/final/<name>-demo.mp4" -frames:v 1 "$VIDEO_DIR/final/poster.jpg"`.
- A claude.ai artifact takes at most 15 MB per file, does not accept `.vtt`, and blocks
  external iframes (Drive, YouTube), so link out instead. Two variants fit: one video per
  chapter under 14 MB each, or a re-encode under 14 MB (crf 25, AAC 96k, `+faststart`).

## Pitfalls

| Pitfall | Fix |
|---|---|
| `getByRole('dialog')` times out | `page.locator('[role=dialog],[role=alertdialog],dialog[open]').last()` (`h.DIALOG`) |
| A native `<select>` never opens in a headless recording | Spotlight it and change the value in place (`h.selectOption`) |
| `getByLabel(…)` matches 2 elements | Use an exact attribute selector, e.g. `input[aria-label="…"]` |
| A clickable card is not an `<a>` | Locate it by role and text, e.g. `locator('[role=button]', {hasText: '…'})` |
| A placeholder inside rich text is not a separate field | Select it with a DOM Range and `focus()`, then `keyboard.type` (`h.findText`, `h.selectText`) |
| Paste into a contenteditable editor without the system clipboard | Dispatch a synthetic `ClipboardEvent('paste')` with a `DataTransfer` (`h.pasteHtml`) |
| A value typed at the end of a chapter is not saved | Autosave is debounced: press `Tab` and wait about 3 s before the chapter ends; check the saved state through the app |
| A slow AI or server answer (5–25 s) | Wait for the result element with a long timeout, not a fixed sleep; trim the silence later |
| A status code that is part of the flow (e.g. 409 with warnings) shows in `errors` | Add it to `expectedErrors`, then check a frame per second that no error message is visible |
| A step locks a record (publish) | Film everything that needs the record open before that step |
| A failed attempt leaves a half-made record | Debug with blocked writes (`ctx.route` aborts non-GET), list every attempt's records |
| Frames every 10 s miss short messages | Around each risky action look at 1 frame per second |
| zsh `noclobber`: `file exists` on `>` | Use `>|` |
| zsh `no matches found` on `--include=*.tsx` | Quote the pattern |
| `{ set -e; …; }` does not stop in zsh | Run multi-step scripts with `bash` |
