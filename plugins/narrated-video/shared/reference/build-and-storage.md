# Long videos: how to build them and where to keep the parts

A practice for long narrated films, drawn from one 8-minute narrated product film (49–57 segments,
4 review rounds, about 20 helpers working in parallel, 7 coordinating sessions). One storyboard and
one `build` did not scale to that: the project grew its own per-segment layer while the film was
being made, and most of the cost came from what that layer lacked at the start. This page describes
the layer to set up first.

How to read the numbers and the status marks on this page:

- **[M]** a count taken from that one project's files and reports: incidents, review rounds,
  segments, copies. None of them is a measured time, and one project is not a benchmark.
- **[A]** an assumption or a design that was not measured or prototyped.
- **Today** what the plugin's scripts (`build.py`, `storyboard.py`, `tts.py`, `record_source.cjs`,
  `film_lint.py`, and `serve.py` and `review.py` of `video-review`) already do.
- **By hand** a structure or rule the team keeps itself, by convention or with its own scripts.
  The plugin does not read or enforce it yet.
- **Planned** a possible future feature of the tool. It does not exist yet; do not call a command
  or a flag named here as if it did.

## What the tools do today

- `build.py` builds one film from one storyboard. `draft` and `build` make every piece again on
  every run, as before. `piece`, `assemble` and `status` keep one piece per segment instead, with
  a key per stage (below); they need an `id` on every segment. The sentence takes and the
  rendered scenes are cached either way.
- The take cache is `tts/<key>.wav` next to the storyboard, one file per sentence. The key covers
  the model, voice, style, the text after the lexicon, the take count, the target pitch, the
  temperature, the seed, the transport, the trim and the loudness (`storyboard.cache_key`).
  `build.py redo` never overwrites an earlier take: it moves the old one to the first free name of
  `tts/<key>.prev.wav`, `<key>.prev.2.wav`, `<key>.prev.3.wav` … and prints the path.
  The name is claimed with an exclusive create, so two `redo` runs on storyboards that share
  `tts/` never get the same one. `voice`,
  `draft` and `build` generate every take that is missing from the cache; there is no switch that
  builds without TTS.
- `voice`, `redo`, `draft` and `build` take two exclusive locks without waiting, first
  `<stem>_work.lock`, then `tts/.lock`. `<stem>` comes from the storyboard's `out`, so the first
  lock is per output, not per storyboard file: a second run on the same `out` stops with exit 2
  and `another build.py writes <stem>.*`. Storyboards with different `out` in one folder share
  `tts/`, so a second run there stops with exit 2 and `another build.py writes takes in <tts>`;
  two runs never write one take at the same time. `frame` takes no lock: it writes no take and
  no `<stem>_work/`. Both lock files stay on disk after the run, empty; the lock itself ends with
  the process, so a file left over never blocks the next run. Do not delete them during a run.
  `redo` skips a take that is already gone when it moves it; with `tts/.lock` only a hand can
  remove one in between. Each run deletes only the unfinished TTS files
  (`<key>.<pid>.tmp.*`) of processes that no longer run, never those of a live one.
- `record_source.cjs --serve <dir>` serves the app from its own static server on `127.0.0.1` and
  stops it at the end. A port that already answers stops it with exit 2 (it can be a stray server
  of another checkout) unless `--reuse-server` says to record that server; `--port auto` takes a
  free port and prints it. Without `--serve` it records whatever answers on the port.
- `record_source.cjs` writes `rec/<name>.json` next to each recording: url, seconds, viewport,
  frames, fps, whether sound was captured, errors (page and console errors, failed requests, and
  responses with HTTP status 400 or more from the page's own origin or for the page itself) and
  the probe log. It does not record the served tree's revision, the storage or the recorder's
  version; the port is there only inside `url`.
- `build.py` (and `tts.py` for its direct callers) splits a precomposed „ѝ“ (U+045D) or „ѐ“
  (U+0450), and their capitals, into the base letter and U+0300 before the cache key, so one
  sound has one key, and says so per sentence.
- `piece <sb> (--seg <id> … | --stale) [--draft] [--force]` builds pieces into
  `<stem>_pieces/<id>/<draft|final>/`; `assemble <sb> [--draft] [--stand-in <id> …]` joins only
  fresh pieces, then music, encode, sheet and manifest as `build`; `status <sb> [--draft] [--json]`
  prints per segment its length, takes, which stages are fresh or stale and why, and `accepted`
  from the review file. `status` writes nothing and takes no lock.
- `video-review` reviews a version joined by `assemble` segment by segment and stores the owner's
  accept in the review file's `accepted`; `review.py diff <target> <vN> <vM>` lists what changed
  per segment between two versions. `film_lint.py` checks a storyboard before review (below).
- `redo --fix` writes `{text, tts}` into the file that holds the sentence (an included segment's
  own file, or the storyboard's list), and appends a `redo` line to `tts/index.jsonl` for each
  take it moves aside: `{"redo": true, "key", "replaces", "prev", "segment", "item", "time"}`.
- `parts <sb> [--draft] [--video <path>]` writes `<video stem>.parts.json` next to the review video
  (default `<stem>.mp4`): the current piece of every segment in the board's order, back to back,
  with a missing piece listed as a stand-in of the segment's `secs`. `video-review`'s "Disk" view
  plays the film from it, so after a new piece the owner reloads instead of waiting for a joined
  film. A stale piece is listed as it is, with a note. A missing piece gets `assemble`'s stand-in
  length (`secs`, its current takes, an earlier piece), else 0 s with a note. The review page reads
  only under the review video's folder, so `parts` stops (exit 2) when a piece lies outside it. It
  takes no lock and writes only that file.
- `record_source.cjs` refuses a take whose captured sound is silent (`--min-level`, default
  −60 dB), and `render_scene.cjs` fails on a request outside the scene's own folder.
- There is no `current.json`, `--retake` or prune of old piece generations. Everything below that
  names one of these is **by hand** or **planned**.

## When this applies

- More than one person or helper changes the video at the same time.
- More than one review round is expected.
- The film is long enough that a full build for every change gets in the way. The one film behind
  this page ran 8 minutes in 49–57 segments; no lower limit was measured.

## One file per segment

The storyboard reads `segments/*.json` in the order of `order.txt` with
`"segments": {"include": "segments/*.json", "order": "order.txt"}` (see `reference/story.md` of
pitch-video). `redo --fix` writes into the segment's own file, never into the storyboard, and the
review manifest's refs name that file (`{"file": "segments/intro.json", "path": "segment.say[1]"}`).

- `film.json`: what is common: voice, style, duck/ramp, music, size budget.
- `order.txt`: the segment ids in film order, one per line.
- `segments/<id>.json`: the narration (`say` with `text` and `tts`), captions, notes, the clip,
  the length cap, the bed.
- A helper changes only its own segment file. [M] A shared storyboard edited by several helpers
  and joined by one integrator lost a top-level key in 3 copies, when a helper's full copy
  predated the key, and text copied from a report carried changed characters. Never hand over
  JSON inside a report; hand over the file.

## Media per segment, not per task

**By hand.** The layout below is a convention; no script of the plugin writes or reads it.
**Today** the tool keeps only its own pieces per segment, in `<stem>_pieces/<id>/<mode>/` (see
[Build keys per stage](#build-keys-per-stage)), and approvals in the review file's `accepted`.

```text
media/<id>/raw/<take-id>/{raw.mp4, raw.json}   every recording, with its provenance
media/<id>/clip/                               the cut used by the build
media/<id>/stems/{voice,app,bed}.wav           whole frames, PCM, same length
media/<id>/piece/{piece.mov, key.json}
media/<id>/current.json                        which raw, clip and take are current
media/src/ + sources.json                      every outside asset, copied in with its sha1
tts/<key>.wav + tts/index.jsonl                the one take cache, append-only
```

[M] Folders named after tasks (`round4-fix-c31/`) made the current recording of a segment
findable only through a report. Paths in specs are relative to the media root; [M] an absolute
path or an mtime in a build key made pieces look stale from another checkout.

Copy outside assets into `media/src/` at the start, with their sha1 in `sources.json`; [M] one
film's images existed only on a web server and had to be fetched again by hand.

## Takes

**Today:** the take cache is content-addressed per sentence; `redo` keeps every earlier take as
`.prev.wav`, `.prev.2.wav` …, and a second `voice`, `redo`, `draft` or `build` on the same
storyboard stops instead of breaking the first. The other rules below are **by hand** until the
tool enforces them.

- The cache only grows. Never delete a take because its text changed; a new text has a new key.
  **Today** `redo` moves the old take to the first free `<key>.prev[.N].wav` and prints the path;
  to get it back, restore the storyboard item so the key is the old one and rename that file to
  `<key>.wav`.
  [M] A home-made build step that deleted a segment's takes when its text hash changed cost a fix
  or a review round at least 7 times, and once deleted a take that had just been copied in.
  Helpers then had to remember to copy wavs between roots: the rule appears 95 times in their
  reports.
- Keep one cache for all checkouts and media roots of the film rather than copying wavs between
  them. `tts/` sits next to the storyboard, so keep one work folder that every checkout and helper
  builds from. **Today** a second `voice`, `redo`, `draft` or `build` stops with exit 2 while the
  first holds `<stem>_work.lock` (same `out`: `another build.py writes <stem>.*`) or `tts/.lock`
  (same folder: `another build.py writes takes in <tts>`): wait for the first and run it again.
- An approved piece is marked `accepted`. **Today** the owner accepts a segment in
  `video-review`'s segment review; the review file keeps `accepted[<id>]` with the version, mode,
  generation, stage keys, takes, by, at and note. `build.py status` shows it, and `film_lint.py`
  reports a segment whose keys or takes changed since as an error (`--changed-ok <id>` makes it a
  warning). Nothing stops a new take: **by hand** the team checks `accepted` before it voices
  that segment again. **Planned:** the build refuses a new take for an accepted segment without
  an explicit `--retake <id>`.
- Gemini TTS is not deterministic: the same text gives another take on every request. A misread
  word is often fixed by one more take before any rewording, and an approved take cannot be made
  again, which is why it is data. `redo` moves the current take aside before it asks for the new
  one; when the request then fails, the segment has no current take until you rename the printed
  `.prev` file back (an automatic rollback is planned).
- One take per segment, when the voice must sound the same from start to end. **Today** a
  segment with `"oneTake": true` is one request for all its sentences, cached whole as
  `tts/<key>.wav` (the key is of the joined text, marked as one take); the wav is never cut. Its
  sentence times come from the N − 1 pauses, among the max(12, N − 1) longest, whose sentence lengths best fit
  the text (near ties go to the longer pauses), and go to `tts/<key>.split.json`
  (`{"sha1", "sentences": [{"a", "b"}]}`, stale when the take's sha1 differs), so captions,
  notes, ducking and the review items stay per sentence. A split saved by an earlier version is
  kept; to get the new choice, run `redo` on the segment or delete `tts/<key>.split.json`. A
  take too short for its text is refused and not cached; when no choice among these pauses fits
  the text in count and seconds per character, the build stops and keeps the take: split the
  text or drop `oneTake`. The check is a guard, not a proof, and its thresholds are only partly calibrated (2026-10-29, real takes of one voice; the upper
  band edge, the silence level and the slack stay [A]): confirm the captions in segment
  review. `redo` on any of its sentences voices the whole segment, and `takes` > 1 picks the
  best of whole-segment takes. [M] An earlier one-take tool cut monosyllabic sentences wrong and
  wrote an empty wav.
- Generate takes only on purpose. **Today** `draft` and `build` also generate every missing take,
  so run `build.py voice` first, listen, and only then `draft` or `build`. **Planned:** the film
  builds without TTS by default and stops on a missing take, and takes come only from an explicit
  voice command.
- **Today** `build.py` appends one line per new take to `tts/index.jsonl` (key, segment, text,
  the text sent, voice, model, the kept take's seed, takes, temperature, seconds, characters,
  seconds per character, time; seed and temperature are null on the Interactions transport), so
  a take can be found and played by something other than its hash. It is append-only; `accepted`
  is in the review file, not here. [M] One film had 101 takes with hash names and no index.

## Stems and the music bus

**Today** each piece generation keeps its narration (`voice.wav`) and the app's sound or bed
(`source.wav`) as PCM stems, and a change in the mix stage mixes again over the kept picture.
Recording with the app's music off is **by hand**; the mix itself is in [audio-mix.md](audio-mix.md).

- Record the app with its own music off. The film's music plays where the storyboard asks
  for it (segments marked `"music": true`), mixed once at the end over the joined film.
  [M] Music baked into recordings forced 17 segments to be recorded again.
- Keep the narration, the app's sound and the slide bed as separate stems per segment. A piece
  is a mix of its stems, so changing the music or the duck needs a new mix, not a new recording
  and not a new picture encode. A new take also makes the picture stale: the take key is part of
  the picture key (see [Build keys per stage](#build-keys-per-stage)).
- A source video without stems (a finished film) cannot give its narration and its app sound
  apart. [M] 17 segments of one such film were recorded again.

## Build keys per stage

`build.py piece` keys each piece per stage. Each key is the first 16 hex of the sha1 of the
canonical JSON of its inputs; `piece.json` keeps the inputs readable, so a stale reason is a
field-by-field diff (`mix: duck 22 → 18`). The keys chain: the picture inputs hold the take key,
the mix inputs the picture key, so a change makes its own stage and every later one stale.

| Stage | Inputs | A change here rebuilds |
|---|---|---|
| take | per sentence the cache key and the sha1 of its wav (a `redo` without `--fix` changes the wav, not the key); a oneTake split file's sha1; the transport | take, picture, mix |
| picture | kind; the source by content (clip, still, slide image; slide and scene html with their folder); the clip's resolved `from`; frames, fps, size, mode; frame/fit/bg/paper/vfade; every caption, note and label as its render input with its start and end; `theme`; `PICTURE_VERSION` | picture and mix |
| mix | each voice item in order (take key and wav sha1, or the pause's seconds), gap, pre; the source (the clip's own sound and its `from`, or the bed's sha1, its resolved start and whether it loops); duck/open; frames; `MIX_VERSION` | the mix only: PCM and a mux over the kept `picture.mov` |

- Files enter by content, never by path or mtime: the same board in another checkout has the same
  keys. `<stem>_pieces/.sha1.json` caches sha1s by path, size and mtime; it is a speed-up, never
  part of a key, and only `piece` and `assemble` write it.
- An html's folder is hashed recursively, skipping the tool's own outputs by name: dot files and
  folders, `*.lock`, the folders `tts/`, `scenes-out/`, `*_pieces/`, `*_work/`, `*.review/`, and
  this board's `<stem>.mp4`, `.voice.wav`, `.source.wav`, `.music.wav`, `.manifest.json`,
  `.timeline.json`, `.md`, `.sheet.jpg`, `.said.txt`, `.srt`, `.review.json`. Files outside the
  folder (`../x`) are not seen: keep what a scene loads inside its folder. The scene cache
  (`scenes-out/`) uses the same hash.
- The bed's start is the slide-index formula; it is in the mix key, so inserting or moving a
  segment re-mixes the later bed pieces, never their picture. The measured loudness is not
  hashed: it follows from the source.
- Each build of a piece is one generation, `<gen>/` = `picture.mov` (video only), `piece.mov`
  (that video and the stereo PCM mix), `voice.wav`, `source.wav`; `gen` is 16 hex of the
  picture and mix keys. It is built in `<gen>.tmp-<pid>/` and renamed in, then `piece.json` is
  replaced last, so a reader sees one whole generation. A complete `<gen>/` that exists already
  is pointed at again; `--force` builds into the first free `<gen>.<n>/` (n = 2, 3, …). Old
  generations stay.
- Locks: `piece` takes `<stem>_pieces/<id>/<mode>.lock` for each segment (fail fast, exit 2),
  then waits for `tts/.lock` (`waiting for tts/.lock (another build.py writes takes)`) while it
  voices missing takes and reads them, and lets it go before the picture work: two `piece` runs on
  different segments both finish. `assemble` takes `<stem>_work.lock`, `tts/.lock` and every
  piece lock, all fail fast. `status` takes none.

`assemble` checks every piece first and stops with exit 1, listing all of them:

```text
piece intro stale: mix: duck 22 → 18
piece outro missing: run build.py piece story.json --seg outro
assemble stopped: 2 of 41 pieces not fresh; build them or pass --stand-in <id>
```

`--stand-in <id>` (by name, once per id) puts a silent slate (the id and "stand-in") in place of
that piece, with no bed and silent music over it (a music run goes on after it): its length is
the segment's `secs`, else the length of its current takes, else the frames of its earlier
piece, else it stops with `stand-in <id>: no length (no secs, no take, no earlier piece)`.
`assemble --draft` joins the draft pieces and stream-copies the video: the quick copy for segment
review. Its manifest carries `tts` and a `piece` object on each segment item (generation paths,
keys, takes, `standIn`), and its rebuild commands are `piece --stale` then `assemble`.

## Every recording carries its provenance

**Today** `rec/<name>.json` holds part of this (see above). The rest is **by hand** or
**planned**.

`raw.json` next to every take: the served tree's revision and whether it was dirty, the URL, seed
and storage, the app's sound switches as requested and as seen by the page, the recorder's
version, the port, the time, the errors, and the take's own checks (requests, sound against the
app's marks, packet holes, sound sources). The cut copies it; the build refuses a clip without it.
[M] A clip of a feature that was later removed could only be recorded again from an old checkout
found by hand.

One recorder driver with a per-segment spec (`rec/<id>.json`: url, storage, bot, warm, secs,
sound) instead of one shell script per segment. [M] 22 copies of the port, cleanup and
sound-default code drifted, and the same class of review finding came back at least ten times.

## Lengths

`maxSecs` per segment is checked on the measured frames: over `floor(maxSecs·fps)` frames is an
error in `piece` and `assemble` (exit 1) and a warning in `voice`, `draft` and `build`, e.g.
`segment intro: 412 frames (13.73 s) over maxSecs 12 (360 frames at 30 fps)`. `status` shows
`/ max N` and `OVER`.

Approved segment lengths are a budget. Each segment has `maxSecs`, and `piece` builds no piece
over it. **By hand:** the plan counts characters against the measured seconds per character (see
[tts.md](tts.md#cut-off-lines-and-duration-estimates)), and a take that does not fit is retried.
A longer scene is the owner's call, not a helper's. [M] One segment grew from about 13 to about
27 seconds and was accepted by a coordinator; the owner sent it back.

## Review: segment first, then the film

**Today** `video-review` has a segment mode for a version joined by `assemble` (usually
`assemble --draft` with `--stand-in` for the pieces not built yet; see the `video-review` skill).

- The page lists the segments with their badges, plays each piece alone with its two stems
  (voice, app sound; a piece has no music, so a segment with `"music": true` gets the film's
  music stem cut to its film time under it), lets
  the owner listen to the takes of each sentence, A against B (listen only: the page picks no
  take; `redo` voices a new one, and an earlier take comes back by hand, see [Takes](#takes)),
  and records `accepted`. Assemble the full film when the round's segments are accepted;
  **by hand**, nothing waits for it. [M] Three ad hoc pages were built for this in one film.
- With every new version, a "what to watch" list: segment, time, what changed, comment ids,
  absolute path of a file that plays it alone. **Today** `review.py diff <target> <vN> <vM>`
  gives it for two versions joined by `assemble`: per segment same, changed (which stages),
  added, removed, moved or stand-in, the comments it answers, and the paths of the new piece and
  takes.
- A transcriber proves words, not stress or endings, and invents text on silence; see
  [tts.md](tts.md#checking-a-line).

## Checks before review (lint)

`pitch-video`'s `film_lint.py` checks a storyboard before a reviewer reads it. It writes nothing
and takes no lock. One line per finding, `error|warning|skip|unchecked <check>: <where>:
<message>`; exit 0 without errors, 1 with errors, 2 on usage, an invalid storyboard, a segment
without `id` or a missing tool:

```bash
film_lint.py story.json --base main      # --review <file>, --changed-ok <id> …, --json
```

- **top keys**, with `--base <git ref>`: a top-level key of the storyboard in that ref and gone now
  is an error; a segment id in that ref (an included storyboard: in its order file) and gone now
  is a warning. Without `--base`: `skip top keys: no --base`.
- **stress marks**, only for a language whose stress marks are combining characters, today
  Bulgarian ([languages.md](languages.md)): a precomposed „ѝ“ / „ѐ“ in a spoken text or its `tts`
  is a warning; the build already replaces it before the take's key.
- **length**: every segment with `maxSecs` within it in whole frames, measured on its takes (the
  split of a `oneTake` take); a segment whose take is missing is skipped.
- **takes**: every take of the storyboard is in `tts/` and not empty.
- **accepted**: a segment in the review file's `accepted` (`--review`, else
  `<stem>.review.json`) whose stage keys or takes differ now, computed as `build.py status` does,
  in the mode it was accepted in, is an error (`accepted segment intro changed since v4: mix
  (duck 22 → 18)`; the reasons only while `piece.json` still holds the accepted keys);
  `--changed-ok <id>` makes it a warning. An input it cannot read is `unchecked`.
- **app voice lines**: where the clip's probe log carries `s.say`, a narration sentence over a
  line the app says is an error; no `s.say` in any log: `skip app voice lines`.

A new lint rule must not invalidate accepted work. One film had 36 precomposed stress letters in
the spoken text of 15 segments the owner had accepted; normalising them would have changed every
take's key and ordered new takes. Its rule became a warning, with the current take hashes allowed,
and the text is normalised only when a segment is voiced again anyway.

Like `status` it needs ffmpeg, ffprobe and an id on every segment. It does not repeat
`check.py`, the numeric check of a built video. Run it on every helper's output. **By hand**,
still: a helper changed only its own segment files, and every recording has provenance and
passed its own checks.

A reviewer's approval that names nothing it ran or read is not a review: ask for the evidence.

## Working with several helpers

- A common frame file (rules, ownership, ports, media root, report shape) plus one short card per
  task, instead of repeating the frame in every prompt.
- Reports: a few lines to the coordinator, the details in a file, the data as files.
- Shared docs (changelog, todo) are written by one docs pass at the end; branches from before it
  conflict otherwise.
- "The service is up", from a helper, is a claim: ask for the logged call.
- A mechanism with findings in two review rounds is a design question for the owner, not a third
  fix.
- Upgrade the plugin or the build tools between rounds, never inside one: a builder commit that
  touched only `redo` staled 45 pieces of one film, and 37 of them came out identical after a
  rebuild of about five minutes. `PICTURE_VERSION` and `MIX_VERSION` change every piece's key on
  purpose.
- Never keep a backup or evidence inside a tool's work folder (`<stem>_work/`, a piece generation
  being built): a take backup put there was wiped by the next build.
- A segment id is permanent. Renaming one (the owner wanted an id that told its place) leaves its
  review comments and accepts under the old id; change the label instead, or keep a map of old to
  new ids.
- The round itself (who reviews what, when the owner sees the output, how comments are batched,
  how a version is published) is in [review-rounds.md](review-rounds.md).
