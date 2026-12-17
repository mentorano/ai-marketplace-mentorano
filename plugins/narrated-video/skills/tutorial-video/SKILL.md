---
name: tutorial-video
description: Use when asked to make a tutorial, demo or walkthrough video of a web app with a synthetic voice-over, a short teaser for one, or to re-voice an existing demo with new narration; also on narration written first and spoken by Gemini TTS (Gemini API key or Vertex AI), Playwright recordVideo of a local app, ffmpeg narration sync, title cards, chapters and subtitles.
---

# Tutorial video with a TTS voice-over

The voice leads and the picture follows. Write the narration first and generate the audio.
Record only after that. The recording waits for each line to finish, so the sync comes from
the recording itself, not from manual editing.

Scripts live in the plugin. Set these once per shell:

```bash
export S="${CLAUDE_PLUGIN_ROOT}/skills/tutorial-video/scripts"   # recording and assembly
export T="${CLAUDE_PLUGIN_ROOT}/shared/scripts"                   # tts.py, transcribe.py, requirements.txt
export VIDEO_DIR="$PWD/tmp/video-<name>"     # the work folder: outputs and default inputs live here
mkdir -p "$VIDEO_DIR" tmp/claude-logs
```

Scripts that need `VIDEO_DIR` stop with exit 2 when it is unset. They never fall back to the
current directory. `tts.py` and `transcribe.py` take explicit paths instead.

Requirements: Python 3.10+, Node 18+, `ffmpeg` and `ffprobe` on `PATH`. Install the Python
packages in a venv of your own and Playwright in a folder of your own, never in the app's tree:

```bash
python3 -m venv "$VIDEO_DIR/.venv" && "$VIDEO_DIR/.venv/bin/pip" install -r "$T/requirements.txt"
export PY="$VIDEO_DIR/.venv/bin/python"
npm install --prefix "$VIDEO_DIR/.node" playwright && npx --prefix "$VIDEO_DIR/.node" playwright install chromium
export PLAYWRIGHT_DIR="$VIDEO_DIR/.node"
```

`playwright install chromium` puts the browser in the Playwright cache
(`~/Library/Caches/ms-playwright` on macOS, `~/.cache/ms-playwright` on Linux), not under the
`--prefix` folder; only the `playwright` package goes there.

With `uv` instead of a venv: `uv run --with numpy "$T/tts.py" …` for the Gemini API key, and
`uv run --with numpy --with 'google-auth[requests]' "$T/tts.py" …` for Vertex AI.

A worked example is in `${CLAUDE_PLUGIN_ROOT}/skills/tutorial-video/examples/`:
`beats.example.json`, `chapters.example.cjs` and a small local `demo-page.html` to record.

## Flow

1. **Explore the real UI before you write a line.** Run a short Playwright script that takes a
   screenshot and `document.body.innerText` of every page the video shows. Take button labels
   from the app's code (`aria-label`, `label=`), not from memory. Block writes while you explore
   (see [recording.md](reference/recording.md#exploring-the-ui)).
2. **Write `$VIDEO_DIR/beats.json` and `$VIDEO_DIR/chapters.cjs`.** Start from the examples.
   - Each chapter is a title, a subtitle and a list of beats (`{id, text}`). The first beat of
     a chapter is its title line and plays over its title card. A chapter with one beat is a
     card only and needs no recording.
   - `say` on a beat is what the voice says when the screen text reads badly. Subtitles show
     `text`.
   - `card: false` on a chapter that stays on the same screen. Then the title shows as an
     in-page caption while the first beat plays, and that beat is recorded too.
   - `teaser` is optional: the first line plays over `teaser_card`, the last over the last
     chapter's card, and each line between has a `clip` that points at a recorded beat.
   - Write for the audience: short sentences, plain words. Details are in
     [recording.md](reference/recording.md#audience-and-length).
   - Then self-review both files with the skill `utils:self-review` (not in the Skill list →
     the same steps by hand) against the owner's brief and the UI you explored in step 1:
     every step the owner asked for has a beat, every label a beat names exists in the app,
     and no beat says what the screen does not show. A wrong line found after TTS costs a
     new take.
3. **Check the file and write the line texts:**
   ```bash
   python3 "$S/assemble.py" check
   python3 "$S/assemble.py" texts
   ```
   `check` prints every schema error and exits 2. `texts` writes `audio/txt/<id>.txt` (from
   `say`, else `text`) and two lists: `audio/short.lst` (up to 45 characters) and
   `audio/long.lst`. Each list holds one beat id per line, with no path and no extension;
   the audio step below builds the paths from the id.
4. **Check the TTS credentials** before any audio. The check prints the backend and the
   credential type, never a key or token:
   ```bash
   "$PY" "$T/tts.py" --check-credentials
   ```
   `GEMINI_API_KEY` set selects the Gemini API. Otherwise Vertex AI is used, with
   `GOOGLE_CLOUD_PROJECT` and a service account key or ADC. See
   [tts.md](../../shared/reference/tts.md#credentials).
5. **Generate the audio, never more than 3 requests open at once.** Many parallel requests get
   HTTP 429. Long lines run 3 processes at a time. Short lines make 6 takes each, so they run
   after the long ones, one process at a time, and `tts.py` sends the takes 3 at a time.
   Count the requests first: each long line is 1 request, each short line 6. The shipped
   example has 4 long and 8 short lines, so 4 + 8 × 6 = 52 requests. While drafting, cut that
   with `--takes 2` on the short lines (4 + 8 × 2 = 20), and regenerate them with the default
   takes for the final cut. Run the block under `bash`; it needs word splitting of `$JOBS`:
   ```bash
   TTS_ARGS=(--language <the beats.json language tag>)   # for a language with a lexicon, add: --lexicon <file>
   # Bulgarian: TTS_ARGS=(--language bg-BG --lexicon "${CLAUDE_PLUGIN_ROOT}/shared/examples/lexicon-bg.json")
   FAILED=""; JOBS=""; n=0
   reap() { for j in $JOBS; do wait "${j%%:*}" || FAILED="$FAILED ${j#*:}"; done; JOBS=""; }
   while read -r id; do
     "$PY" "$T/tts.py" "${TTS_ARGS[@]}" "$VIDEO_DIR/audio/txt/$id.txt" "$VIDEO_DIR/audio/$id.wav" > "$VIDEO_DIR/audio/$id.log" 2>&1 &
     JOBS="$JOBS $!:$id"; n=$((n + 1)); if [ $((n % 3)) -eq 0 ]; then reap; fi
   done < "$VIDEO_DIR/audio/long.lst"; reap
   while read -r id; do
     "$PY" "$T/tts.py" "${TTS_ARGS[@]}" "$VIDEO_DIR/audio/txt/$id.txt" "$VIDEO_DIR/audio/$id.wav" > "$VIDEO_DIR/audio/$id.log" 2>&1 || FAILED="$FAILED $id"
   done < "$VIDEO_DIR/audio/short.lst"
   cat "$VIDEO_DIR"/audio/*.log
   [ -z "$FAILED" ] || echo "TTS FAILED, run these lines again:$FAILED" >&2
   [ -z "$FAILED" ]   # exit status 1 when a line failed
   ```
   The `--language` tag must be the `language` of `beats.json` (for example `bg-BG`). Without
   it `tts.py` uses `en-US` and styles the voice as a native en-US speaker. The lexicon and the
   per-language settings are in [languages.md](../../shared/reference/languages.md).
   `beats.json` has no per-beat language. A line in another language than the film's (an English
   line in a Bulgarian film) is voiced on its own: delete its id from `audio/long.lst` or
   `audio/short.lst` before the block above (`texts` writes it back, so delete it again after
   each `texts`), then run `tts.py` for that one line with its own `--language` tag (for example
   `en-US`) and no `--lexicon` of the film's language. A line with a non-Bulgarian `--language`
   skips bg-stress automatically. Write it to `audio/<id>.wav`; it is then assembled like any
   other line.
   A Bulgarian line is stressed before its TTS request (cached in
   `audio/.stress/`); a line not in that cache needs `BG_STRESS_URL` (plus `BG_STRESS_API_KEY`
   unless the server is local), the bgm-stress plugin (local model, needs `uv`) or the bg-stress
   plugin (a private server's client) installed, else it fails with exit 2 and the fix. `--no-stress` in `TTS_ARGS` voices
   it unmarked, with a warning ([automatic stress](../../shared/reference/languages.md#automatic-stress)).
   Read every log line: backend, model, voice, style, seconds of audio and seconds per
   character. A line far shorter than its estimate may be cut off. A line far longer may have
   its style read aloud. See [tts.md](../../shared/reference/tts.md#cut-off-lines-and-duration-estimates).
   Check lines with a known misreading with `transcribe.py`
   ([tts.md](../../shared/reference/tts.md#checking-a-line)).
6. **Record one chapter, then look at its contact sheet before the next one.** Each chapter
   gets a fresh browser context. `record.cjs` and `cards.cjs` run `assemble.py check` first.
   ```bash
   c=c1; L=tmp/claude-logs/rec-$c-$(date +%Y%m%d-%H%M%S).log
   APP_BASE=http://localhost:<port> node "$S/record.cjs" $c > "$L" 2>&1 && python3 "$S/sheet.py" $c >> "$L" 2>&1 || { tail -n 25 "$L"; echo "FAILED $c"; }
   ```
   Open `$VIDEO_DIR/raw/<chapter>/sheet.png` (2 frames per beat, at 30 % and 90 % of its
   audio). Fix the chapter until the sheet is right, then record the next one. A failed
   chapter leaves `$VIDEO_DIR/raw/<chapter>/error.png` and a `timeline.json` with
   `complete: false`. To record again chapters you have already reviewed, loop under `bash`
   and stop at the first failure of either script:
   ```bash
   for c in c1 c2 c3; do L=tmp/claude-logs/rec-$c-$(date +%Y%m%d-%H%M%S).log
     { APP_BASE=http://localhost:<port> node "$S/record.cjs" $c && python3 "$S/sheet.py" $c; } > "$L" 2>&1 || { tail -n 25 "$L"; echo "FAILED $c"; break; }; done
   ```
   Then look at every sheet again. Do not wrap the loop in a zsh `{ set -e; …; }` block; it
   does not stop there.
7. **Render the title cards:** `node "$S/cards.cjs"` writes `cards/<id>.png`. Cards are HTML
   rendered to PNG, so ffmpeg needs no `drawtext`.
8. **Assemble:** `python3 "$S/assemble.py"`. It refuses a chapter whose recording is missing
   or incomplete, places every line at its recorded time, writes `final/<name>-demo.mp4` and
   `final/subtitles.srt`, the teaser when `beats.json` has one, and normalises loudness to
   about -16 LUFS. `python3 "$S/assemble.py" teaser` builds only the teaser. Keep the
   `CHAPTER <start> <dur> <title>` lines it prints.
9. **Optional:** `python3 "$S/cut_silence.py" final/<name>-demo.mp4 final/subtitles.srt final/<name>-cut.mp4 final/subtitles-cut.srt`
   (paths relative to `VIDEO_DIR`) cuts silences longer than 6 s (from long waits for the app) and shifts the subtitles.
10. **Final check** (below).

To re-voice a video without recording it again, see
[recording.md](reference/recording.md#re-voicing-without-re-recording).

## Review with video-review

`assemble.py` writes `final/<name>-demo.manifest.json` next to the demo, and
`final/<name>-teaser.manifest.json` when `beats.json` has a teaser. Each lists the chapters
(or teaser parts), the narration beats and the subtitle cues (times marked as estimates), with
their times on the final video and a `ref` into `../beats.json` (`chapters[2].beats[0]`). The
cut from `cut_silence.py` has no manifest; review it as an external video.

To let the owner comment on the video element by element in a local page:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/video-review/scripts/serve.py" "$VIDEO_DIR"
```

That opens the demo; pass `"$VIDEO_DIR/final/<name>-teaser.manifest.json"` for the teaser. The
comments land in `final/<name>-demo.review.json`. Rebuild from them only when the owner asks in
the chat, following the `video-review` skill (it archives the old version first).

## What the voice must not get

- **The text is spoken verbatim.** Everything in it is read aloud. Only the tags `<breath>`,
  `<laugh>` and `<short pause>` are allowed.
- **The style never goes in the text.** `tts.py` sends it in the `speech_metadata.style`
  field, where it is not read aloud. A style written before the text is read aloud and makes
  the line several times longer. See [tts.md](../../shared/reference/tts.md#what-the-model-reads-aloud).
- Report the voice and the model from the run log, never from memory.

Backend status: the Vertex AI path was verified end to end on 2026-10-23. With an API key, `tts.py`
speaks through the Gemini Interactions API by default (`--gemini-transport interactions`). `--gemini-transport generate` sends the Vertex request to `:generateContent` instead. Both are
unit-tested; neither has been run live with this plugin yet. The Interactions request carries no temperature or seed, so on that transport
pitch stability rests on the takes picked by pitch (`--takes`). If it fails, see
[tts.md](../../shared/reference/tts.md#gemini-api-key-path-what-to-check-first).

## Environment and safety

- **Record a local app only.** `record.cjs` refuses any `APP_BASE` but `http://localhost:*`,
  `http://127.0.0.1:*` and `file://` unless `ALLOW_REMOTE=1`. Many dev setups log in without
  a password; such an app must not be reachable from the network. Bind its server to
  `127.0.0.1`.
- **Use your own free ports.** Check with `lsof -iTCP:<port> -sTCP:LISTEN` before you start a
  server. Never take or stop a port another person or session uses.
- **Stop only your own processes at the end**, then check that their ports are free and the
  other ports still listen.
- **Synthetic data only.** No real names, emails or documents in the frame. Use a local
  database, seed it with made-up records, and never show admin screens unless the video is
  about them. List every record you created in your report.
- Keep secrets out of the frame and out of logs: `tts.py` never prints a key or a token.
- `VIDEO_DIR` holds large files. Keep it in a gitignored folder.

## Final check

- Take a frame every 10 s of the whole video, tiled into sheets, and read every sheet:
  `ffmpeg -i "$VIDEO_DIR/final/<name>-demo.mp4" -vf "fps=1/10,scale=320:-1,tile=4x6" "$VIDEO_DIR/work/check-%02d.png"`.
  Frames every 10 s miss short messages, so around every risky action look at 1 frame per
  second.
- No error messages, no UI strings in the wrong language, no admin screens, no subtitles burned
  into the picture.
- Only synthetic data is visible.
- Audio and video lengths match: `ffprobe -v error -show_entries stream=codec_type,duration "$VIDEO_DIR/final/<name>-demo.mp4"`.
- No cut-off line (seconds per character in the logs, and the last words in the frames) and
  no silence over 6 s: `ffmpeg -i "$VIDEO_DIR/final/<name>-demo.mp4" -af silencedetect=n=-40dB:d=6 -f null -`.
- A transcript proves words, not stress or endings, and a local transcriber invents text on
  quiet stretches; see [tts.md](../../shared/reference/tts.md#checking-a-line). Approved takes are
  never regenerated by a re-voice of other lines.
- Loudness is about -16 LUFS: `ffmpeg -i "$VIDEO_DIR/final/<name>-demo.mp4" -af ebur128 -f null -`.
- The number of subtitles equals the last number in the `.srt`.
- `git status` is clean, and your own servers are stopped.

## Reference

- [shared/reference/tts.md](../../shared/reference/tts.md): backends, credentials, the request, style, stable
  pitch and tempo, rate limits, cut-off lines, checking a line.
- [reference/recording.md](reference/recording.md): beats, chapters, recording, cards,
  assembly, re-voicing, subtitles, teaser, pitfalls.
- [shared/reference/languages.md](../../shared/reference/languages.md): pronunciation and language tuning, with
  Bulgarian as the worked example.
