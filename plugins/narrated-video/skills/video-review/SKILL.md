---
name: video-review
description: Use when asked to review a video and leave comments on it in a local web page, or to read, act on or answer such comments; also on reviewing a video built by pitch-video or tutorial-video element by element (segments, narration lines, captions, notes, music, app sound), comments at a time, a time range or a drawing on a paused frame, muting the voice, the music or the app sound, comparing versions, a local MP4 or WebM file, or rebuilding a narrated video from the owner's open comments.
---

# Review a video in a local page, with comments for the agent

The owner watches the video in a local web page and leaves comments on what is wrong and what
must change. Every comment goes into one JSON file next to the video, in a shape an agent reads
easily. Two kinds of video:

- **External video**: any local file the browser plays (MP4 H.264/AAC, WebM). Comments attach
  to a time or a time range, and optionally to a drawing on a paused frame.
- **Skill video**: a video built by `pitch-video` (`<stem>.mp4`: `build`, `draft` or `assemble`) or
  `tutorial-video` (`final/<name>-demo.mp4`, `final/<name>-teaser.mp4`). Each build writes
  `<stem>.manifest.json` next to the video. The page then also shows the elements the video is
  built from as timeline lanes, and each element can get its own comment. The tutorial cut
  (`final/<name>-cut.mp4` from `cut_silence.py`) has no manifest and is reviewed as an external
  video.

The page never rebuilds anything. A rebuild from the comments happens only after the owner
asks for it in the chat (see [Regenerating from the comments](#regenerating-from-the-comments)).

Scripts live in the plugin. Set these once per shell:

```bash
export R="${CLAUDE_PLUGIN_ROOT}/skills/video-review/scripts"   # serve.py, review.py
mkdir -p tmp/claude-logs
```

`R`, not `S`: in a manifest's `rebuild` commands `$S` means the scripts folder of the skill
that built the video (see step 4 below).

Requirements: Python 3.10+ (stdlib only) and a browser. `ffprobe` on `PATH` is optional; with
it the page knows the frame rate of an external video, otherwise a frame step is 1/30 s.

## Start the page

`serve.py <target> [--teaser] [--port 8765] [--no-open]` binds `127.0.0.1` only, prints the URL and opens
the browser unless `--no-open`. When the port is taken it tries the next 10 ports, then stops
with a clear message and exit 2 (as on a target it cannot open). On the first start it creates
the review file. Run it in the background with a log, and stop it when the review is over:

```bash
L=tmp/claude-logs/review-$(date +%Y%m%d-%H%M%S).log
python3 "$R/serve.py" <target> > "$L" 2>&1 &   # it prints the URL to the log
```

The target:

| Video | Target |
|---|---|
| External video | the video file: `python3 "$R/serve.py" clip.mp4` |
| Pitch | the storyboard (it finds the manifest of its `out`): `python3 "$R/serve.py" "$SB"`; or the `<stem>.manifest.json` |
| Tutorial demo | the work folder: `python3 "$R/serve.py" "$VIDEO_DIR"` (→ `final/<name>-demo.manifest.json`) |
| Tutorial teaser | the teaser manifest: `python3 "$R/serve.py" "$VIDEO_DIR/final/<name>-teaser.manifest.json"` |

A review file (`<stem>.review.json`) is also a valid target. A skill video whose manifest is
missing was built before the skill wrote one; build it again to get the lanes.

A file the browser cannot play shows a message with an `ffmpeg` command that makes an MP4 copy;
the app does no transcoding. The command has this shape:

```bash
ffmpeg -i in.mov -c:v libx264 -pix_fmt yuv420p -c:a aac -b:a 160k out.mp4
```

What the owner does in the page: play, seek, frame step (`,` `.`), speed; `space` play/pause,
`c` comment at the current time, `?` the keyboard list (also the `?` button), `i`/`o` set a range, `d` draw on the paused frame (rect,
arrow, freehand, each with an optional label), `Esc` cancel. Skill videos add the lanes (click
an item to seek and to see its full text, times and `ref` on the right, a comment button on each
item; the lanes open zoomed to a minute and follow the playhead: `+` `-` `0`, the zoom buttons,
or ⌘/Ctrl + wheel), the current and next narration line under the
player, a version selector, and per-stem mute toggles (voice / app sound / music) when the
manifest lists stems; the muted mix is approximate. Every action is saved at once. The
comment list and the lanes hide closed and won't-fix comments until "Show closed" is ticked;
"Hide older" hides the comments made on a version older than the one shown. Both toggles only
change the view, never the review file.

"⧉ Detach video" (`p`) opens the video alone in a new window (`app/screen.html`) for a second
screen or a projector: drag it there and click in it to go full screen (`F`, a double click
leaves). The main page stays in charge: the timeline, comments, drawing and the version selector
drive that window over a BroadcastChannel (play, pause, seek, frame step, speed, version). The
sound moves to the window; the main page is silent while it is open, and the stem toggles wait
until it closes (the window plays the full mix). A browser that blocks sound there starts it
muted: one click in the window turns it on. The pop-up blocker must allow the page. "Close
screen" (or `p`) closes it.

## Segment review (pitch `build.py assemble`)

A pitch video joined by `build.py assemble` (usually a quick draft, `assemble --draft` with
`--stand-in` for the pieces not built yet) carries in its manifest a top-level `tts` (the take
folder) and, on each item of the segments track, a `piece`: the generation it was joined from
(`mode`, `gen`, `path` to `piece.mov`, `stems` voice and source, `keys` take/picture/mix,
`takes` [{item, key, sha1}]), or `standIn: true` for a segment with no piece yet, and `music: true`
when the segment is in a music run. Such a
version adds a "Parts" switch in the page's header. A manifest from the plain `build` has
neither; the page then shows no switch and works as above.

### In the page

- The list shows every segment with its film time, length and badges: "newer piece on disk"
  (the piece was rebuilt after this version), "accepted vN" or "accepted vN, changed" (the keys
  or take sha1s differ from the accepted ones), "stand-in", "not playable", and, accepted or not,
  "changed since vN" or "new since vN" against the version before this one (its tooltip names what
  changed the way `review.py diff` does: take, picture, mix, music, stand-in → piece).
- The selected segment plays its own `piece.mov` with mute toggles over its two stems (voice,
  app sound). A piece has no music; for a segment inside a music run the page plays the film's
  music stem cut to the segment's film time under it, in sync, with its own "Music (film)" mute
  (`Music (film v<n>)` when the piece is newer than the film version), so the segment sounds as
  in the film. A stand-in, or a piece whose generation folder is gone, cannot play or take a
  comment; the page says why.
- Takes, per sentence, listen only: A is the line's current take file (after a `redo` without a
  new `assemble` it differs from the piece, whose take is then a `.prev` file), B an earlier take of
  the same line (`.prev` files and the takes a `redo` replaced); the `tts/index.jsonl` text, voice, seed
  and seconds show when present. The page picks no take: pitch `redo` voices a new one, and an
  earlier take is restored by hand (see the `pitch-video` skill, "Fixing one line").
- "Accept" (with an optional note) stores the acceptance in the review file; "Undo accept"
  removes it. Both are off for a stand-in and for a piece that is not the one on disk; a 409
  from the server means the piece changed since the version shown: reload. The agent never
  accepts.
- `c` (or "Comment") makes an ordinary comment on the segment item of the shown version, at
  film time `a + t` for piece time `t`, so it shows in the film view at the same place.
  `space` and `,` `.` act on the piece; there is no drawing in segment mode.
- "▶ All" plays every playable segment one after the other from the selected one (stand-ins
  are skipped); "■ Stop" stops it. The voice / app sound mutes carry from piece to piece.

### The parts on disk ("Disk")

To change one segment and watch the whole video without joining a new film, a producer writes
`<video stem>.parts.json` next to the review video (for a pitch video: `build.py parts <sb>
[--draft] [--video <review video>]`, see the `pitch-video` skill): `{format: "narrated-video-parts", version: 1,
made, total, segments: [{id, a, b, text, kind, piece}]}`, the segments in the script's order,
`a`/`b` in parts time (the pieces back to back), `piece` as in a manifest (or `standIn: true`)
with its paths relative to the review folder. It names the CURRENT piece of each segment, so after
a rebuild of one piece the producer writes it again and the owner reloads; no new version is
recorded. Its paths are relative to the folder of the parts file.

When that file exists, segment mode shows a "Disk" switch: the list becomes the parts, played from
the files on disk, with "changed since vN" (the piece is not the one in the shown version) or "not
in vN" badges; "changed only" lists only the parts that changed. "▶ All" then plays the whole video from its parts (or only the changed ones). A comment on a part carries
its real place at the start of its text, `[part <id> · <t> s · gen <gen>] <comment>` (the part id, the
time in that piece, the piece's generation; read it with `parseDiskTag` in `app/lib.js`), because the
server keeps only a film anchor on the shown version: the part's segment item at film time `a + t`
(clamped to that segment, so a part that got longer keeps its real time only in the tag), or, for a
part that is not in the version, the end of the version segment just before it in the parts order
(else the start of the first). The tag is the authoritative place; parse it with
`^\[part (\S+) · (\d+(?:\.\d+)?) s · gen (\S+)\]` (gen `-` = none). `review.py summary` and `diff`
still see only the film anchor: such a comment is grouped under the anchor segment's `ref` and
`item_text`, and `diff` counts it addressed when that anchor segment changes, not the tagged part, so
an agent acting on comments reads the tag first. The comment list shows the tag's place; clicking
such a comment in "Disk" opens the part at its time; editing keeps the tag. Accept and the takes stay in the version view. Under a part inside a music run the page
plays the shown film's music slice, as for a newer piece. The page only reads the file (`/media/`);
the joined film is made once all parts are ready.

The part's text shows under the video and its controls, at most 3 lines until "more" opens it: a
part whose text was a page of build notes pushed the player out of sight. A part with no text of
its own borrows the shown version's segment text only when that is at most 200 characters.

### On the server

| Route | Does |
|---|---|
| `GET /api/segments?version=n` | `{version, tts, segments: [...], index: {key: line}}`; per segment with a `piece`: `id`, `track`, `a`, `b`, `text`, `piece` (as stored, paths relative to that manifest's folder), `disk` (`{gen, keys, built_at}` of `piece.json` now, or `null`), `live` (the disk generation is this version's), `playable` (this version's generation folder exists), `accepted` (or `null`), `acceptedSame` (its keys and take sha1s equal this piece's), `since` (`{version, status, stages}`: the `review.py diff` row of this segment against the version before, or `null` for the first version or one whose previous manifest is unreadable), `takes: [{item, key, sha1, a, b, index}]` with `a` = `<key>.wav` and `b` = the earlier takes (`<key>.prev[.N].wav`, then the keys it replaced by `replaces` lines of `index.jsonl`, with their `.wav` and `.prev` files), each `{name, key, size, mtime}`, empty files left out, newest first; `index` (per segment, and the top-level one for all segments) maps each listed key to its last `index.jsonl` take line (text, voice, seed, secs), else its last redo line; `takes[].index` is the line of the take's own key (or `null`); `music` (`{path, a, b}`: the manifest's music stem, relative like the other paths, and the segment's film interval, or `null` outside a music run). 400 bad `version`, 404 no such version or no readable manifest |
| `GET /takes/<n>/<name>` | one take of version n's `tts` folder: `name` matches `^[0-9a-f]{16}(\.prev(\.[0-9]+)?)?\.wav$` and its key is one the listing of version n offers; 404 otherwise. `/media/` serves only the review file's folder, and the take folder may sit outside it, next to the storyboard |
| `POST /api/segments/<id>/accept` | body `{version, note?}`; under the review lock: the segment exists in that version, is not a stand-in, and its `gen` is the one `piece.json` points at now; then writes `accepted[id]` and answers 200 with that entry. 400 body, 404 id, 409 `the piece of <id> changed since v<n>: reload` or `a stand-in cannot be accepted` |
| `DELETE /api/segments/<id>/accept` | removes `accepted[id]` under the review lock and answers 200 `{"unaccepted": "<id>"}`; 404 when not accepted |

`<id>` matches `^[A-Za-z0-9_-]+$`. The server only reads pieces and takes: it writes nothing into `tts/` or the piece folders and
takes neither `tts/.lock` nor the build's work lock (a build holds `tts/.lock` to its end). A
`.prev` take that `redo` is still copying may play cut short once; reload.

## The review file

One file per reviewed video, written only through `review.py` (the server uses it too), never
by hand:

- `<stem>.review.json`: next to the manifest (skill video) or next to the video (external).
- `<stem>.review/frames/<comment id>.png`: the paused frame with the drawing burned in, at the
  video's native size.
- `<stem>.review/versions/v<N>/`: archived versions (video, manifest, stems), never changed.
- `<stem>.review.lock`: the lock every change takes.

Every relative path in it is relative to the review file's folder. What it holds:

- `subject`: `{"type": "skill", "manifest": "pitch.manifest.json"}` or
  `{"type": "external", "video": "clip.mp4"}`.
- `versions[]`: `{n, video, manifest, built_at, archived_at, note}`; `current_version`; and
  `pending` (the version number an archive is waiting for, else `null`). An external video has
  one version only.
- `comments[]`, each with:
  - `id` (`c1`, `c2` … never reused after a delete) and `version` (the version it was made on);
  - display labels: the page shows a comment id as stored (`c15`) and a numbered element id with `p`
    in place of `c`/`seg-` (`c03.v1` → `p03.v1`); the file, the API and `review.py` keep the
    real id, so when the owner says "p03" use `c03`;
  - `anchor`: `t` (a point) or `a` + `b` (a range), in seconds of that version; on an element
    also `track`, `item`, `item_text` and `ref` (`{file, path}`, e.g.
    `{"file": "pitch.json", "path": "segments[3].say[1]"}`). The server copies `item_text` and
    `ref` from the manifest when the comment is made, so they still name the target after a
    rebuild moved or removed the item. Item ids are positional: the same id in a later
    version may be a different element;
  - `text`: what the owner wants;
  - `frame` (optional): `image` (the PNG) and `shapes` (`rect {x,y,w,h}`, `arrow
    {x1,y1,x2,y2}`, `path {points}`, each with an optional `label`, coordinates 0..1);
  - `status`: `open` → `addressed` (agent, after a rebuild, with a note) → `closed` (owner) or
    back to `open` (owner reopens); `wontfix` (owner or agent, with a note);
  - `resolution`: the last status change `{status, version, note, by, at}`, and `history[]`:
    every status change, append-only.
- `accepted` (segment review only, see [Segment review](#segment-review-pitch-buildpy-assemble)): `{<segment id>: {version, mode, gen, keys, takes,
  by, at, note}}`, the owner's accept of a segment's piece as built in that version. Written only
  by the page through `review.py`; the agent never accepts.

## review.py

`<target>` is the same as for `serve.py`; for the tutorial teaser, `"$VIDEO_DIR" --teaser`
also works. Exit codes: 0 OK; 1 a precondition failed and nothing changed (the message says
which); 2 usage.

```bash
python3 "$R/review.py" summary <target>
python3 "$R/review.py" archive <target> --note "c1 c2 c4"
python3 "$R/review.py" record <target>
python3 "$R/review.py" resolve <target> c2 --status addressed --note "slower TTS text"
python3 "$R/review.py" resolve <target> c3 --status wontfix --note "the music is the owner's pick"
python3 "$R/review.py" diff <target> v3 v4 [--json]
```

- `summary`: the open comments grouped by input file and `ref.path`, one block per comment:
  id, version, anchor, item text, comment text, frame image path. Read this first.
- `archive`: before a rebuild (skill video only). Copies the current video, its manifest and
  its stems to `versions/v<N>/` and sets `pending = N + 1`. `--note` is written on version N, the
  one being archived, and replaces a note it had: one publish wiped an earlier version's
  description that way. Put the comment ids there, or leave `--note` out when version N already
  has a note you want to keep. It refuses, changing nothing, when
  an archive is already pending, the video is missing, or `versions/v<N>/` exists; a `v<N>`
  left without `pending` must be removed by hand.
- `record`: after the rebuild. Adds the new version from the live video and manifest and
  clears `pending`. It refuses until the live manifest is valid and its `built_at` is newer
  than the archived one, so a failed rebuild cannot be recorded; fix, rebuild, run it again.
  Without a pending archive it refuses ("nothing archived").
- `resolve`: one status change by the agent, `addressed` or `wontfix`, the note required; it
  is recorded at the current version (run it after `record`). A status change the owner makes
  in the page carries the version shown there.
- `diff`: what changed per segment between two versions (`v3` or `3`), read-only, no lock.
  One line per segment of either version: its time in the later version, then `same`,
  `changed: take, picture, mix, music` (the stages whose `piece.keys` or take sha1s differ; `music` when
  the segment's own `"music"` flag differs: music is a film layer outside the piece), `added`,
  `removed`, `moved i → j, …` (positions from 1 in the segments track), `stand-in`,
  `stand-in → piece`, `piece → stand-in`, or `no keys (built by build)` for a version without
  pieces. A changed segment also names the comments it `addresses` (an `addressed` or
  `wontfix` entry in a version after the earlier one, up to the later one, on the segment or on
  an element whose `parent` it is) and the absolute path of its new `piece.mov`; a changed
  take gets its own line with the absolute take path and the key it replaced. Exit 1 on an
  unknown version or one without a readable manifest, 2 on usage. Use it for the "what to
  watch" list in step 6 below.

## Regenerating from the comments

**Only when the owner asks in the chat** (for example "rebuild with the comments"). Never
rebuild on your own, and never because a comment exists. External videos get comments only:
give the owner the summary to act on by hand.

1. **Read the comments.** `python3 "$R/review.py" summary <target>`. Read every open comment,
   its `ref` and its frame image. The `ref` names the input that made the element (storyboard
   segment, say item, caption, note, music block; `beats.json` chapter, beat, teaser line).
   The anchor is the element that was selected, not always the one the owner means: when a
   comment quotes words, find them in the inputs first. In one round, two comments quoted text
   that existed only in another segment; plan those where the text is and ask the owner.
   Start only when the owner says the pass is done, and group the comments by segment, so each
   segment gets one rework and one new take.
2. **Plan the changes per input**: storyboard, `beats.json`, music block, captions, notes. A
   comment you cannot act on, or can read two ways: ask the owner; do not guess. Give the readings
   and your recommendation: "remove the generated one" meant the generated picture, was read as
   the new voice, and the segment went back and forth over three rounds.
3. **Archive every reviewed output the rebuild rewrites**, with the comment ids as the note:
   ```bash
   python3 "$R/review.py" archive <target> --note "c1 c2 c4"
   ```
   - pitch: the one video.
   - tutorial: the demo, and also the teaser when `beats.json` has a teaser and the teaser has
     a review file, because `assemble.py` without arguments rebuilds both
     (`python3 "$R/review.py" archive "$VIDEO_DIR" --teaser --note …`). `assemble.py teaser`
     rewrites only the teaser, so then archive only the teaser.
4. **Edit the inputs, then rebuild** with the skill's normal commands and the manifest's
   `rebuild` block: run its `commands` in `rebuild.cwd` (relative to the manifest's folder),
   with every `rebuild.env` variable set (a relative value is a path relative to the manifest's
   folder) and `S` pointing at the scripts of the manifest's `skill`:
   ```bash
   export S="${CLAUDE_PLUGIN_ROOT}/skills/<skill from the manifest>/scripts"
   ```
   - **pitch**: `build` (see the `pitch-video` skill). The TTS cache keeps every unchanged
     line; `redo` alone does not rebuild the video. A version joined by `assemble` is rebuilt
     with its manifest's `rebuild.commands` (`piece --stale`, then `assemble`): only the stale
     pieces are built again. A command starts with the Python that made the build; a build run
     in a temporary `uv run --with` env is written as `uv run --no-project --with numpy python3`,
     plus `--with 'google-auth[requests]'` when that env had it (then `uv` must be on `PATH`).
   - **tutorial**, in this order (see the `tutorial-video` skill): `assemble.py texts`; TTS for
     the changed lines only; `cards.cjs` when a chapter title or subtitle, the teaser card or `brand` changed (the cards carry
     the brand colours);
     record again only the chapters whose actions changed, plus every `card: false` chapter
     whose `title`, `subtitle`, `caption_top` or `caption_left` changed, and every chapter
     when `brand` or `zoom_target` changed (those are burned into the recording); look at the
     new sheets; `assemble.py`. When the old video was cut with `cut_silence.py`, cut the new one again;
     the cut file is reviewed as an external video.
   Log every build to `tmp/claude-logs/` as the video skills do.
5. **Record and resolve.** For each archived output:
   ```bash
   python3 "$R/review.py" record <target>
   ```
   It refuses until the rebuild succeeded. Then mark each comment you acted on:
   `review.py resolve <target> <id> --status addressed --note "<what changed>"`; a comment you
   decided with the owner not to change gets `--status wontfix` and the reason. Leave the
   others `open` and say why in the chat.
6. **Tell the owner to reload the page** (or start `serve.py` again). The page shows the new
   version; the old comments stay, greyed, with their version, for comparison; the owner
   closes or reopens each addressed comment.
   With the reload, give a short "what to watch" list: per changed segment its time in the new
   version, what changed (picture, voice, sound), the comment ids it answers, and the absolute
   path of a file that plays it alone: an `ffmpeg -ss … -t …` cut of the new video, which has
   the final sound. A piece (`<stem>_pieces/<id>/<mode>/<gen>/piece.mov`, or the pieces
   `build --keep` leaves in `<stem>_work/`) has no music: the music is mixed in after the
   pieces are joined, and only in the segments the storyboard marks `"music": true`. For a version built by `assemble`, `review.py diff <target> v<N> v<M>`
   gives the list: the changed segments, their stages, the comments they answer and the piece
   and take paths. Otherwise compare the new version with the archived one segment by segment
   by the inputs each segment was built from, so the list names only what really changed.
   For each changed segment add a before/after contact sheet with the narration words under the
   frames and a short voice-only A/B file of the changed window, and say which checks ran by
   machine and what still needs the owner's ear; never imply that the film was watched end to end
   when it was not. Running the rounds of a long film:
   [review-rounds.md](../../shared/reference/review-rounds.md).

## Environment and safety

- The server binds `127.0.0.1` only, refuses other `Host` and `Origin` headers, and makes no
  external request; no auth beyond that. It serves the page from `app/`, files under the review
  file's folder on `/media/`, and on `/takes/` only the take files the segment listing offers,
  from the manifest's `tts` folder, which may lie outside the review folder.
- **Use your own free port** (check with `lsof -iTCP:<port> -sTCP:LISTEN`) and **stop only your
  own server** at the end, then check its port is free.
- Change the review file only through `review.py`; every change takes the lock and is written
  atomically, so the page and the CLI can run at the same time. The owner may keep commenting while
  a version is published: compare the comment count before and after.
- Replace the live video atomically (copy to a temporary name in the same folder, then move it
  over), so the open page never reads half a file. The server answers `HEAD` like `GET` without the
  body, and byte ranges with 206.
- Review files and archived versions hold large files: keep them in the gitignored work folder
  next to the video.
- Build the reviewed video and its manifest into that work folder, not into a temporary
  checkout. `archive` copies only the video, the manifest and its stems; the current version,
  and the inputs and `ref`s of every manifest, keep pointing at the live files. When those live
  in a helper's worktree, that worktree cannot be cleaned up. Once it is gone, a missing video
  stops the current version playing and makes `archive` refuse, a missing stem makes `archive`
  refuse, and missing inputs break the next rebuild.
