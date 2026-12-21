# TTS: Gemini text-to-speech for narration

Everything here was learned making several demo videos of a web app.
Numbers keep the conditions they were measured under. Unless a line says otherwise, they were
measured on Bulgarian text, voice Algieba, model `gemini-3.8-flash-tts`, in 2026-10. Treat them
as a starting point for another language or voice, not as a rule.

## Command

```
tts.py <in.txt> <out.wav> [--backend auto|gemini|vertex] [--gemini-transport interactions|generate]
       [--model ID] [--voice NAME]
       [--style TEXT] [--language TAG] [--lexicon FILE] [--temperature T] [--seed N]
       [--takes N] [--parallel N] [--target-f0 HZ] [--project ID] [--location LOC]
       [--trim] [--loudnorm LUFS] [--no-stress] [--stress-cache DIR]
tts.py --check-credentials [--backend …]
```

Defaults: backend `auto`, Gemini transport `interactions`, model `gemini-3.8-flash-tts`, voice `Algieba`, language `en-US`,
temperature `0.3`, seed `1`, parallel `3`, location `global`, project from
`GOOGLE_CLOUD_PROJECT`, trim off, loudnorm `0` (off). The output is a 24 kHz mono 16-bit wav;
with `--trim` or `--loudnorm` it is 48 kHz mono 16-bit (see "Trim and loudness").

With a Bulgarian `--language` (`bg`, `bg-BG`) `tts.py` stresses the line before
any TTS request: lexicon, precomposed ѝ/ѐ split, acute → grave, then the grave marks of a
bg-stress server or of the bgm-stress plugin's local model
(see [languages.md](languages.md#automatic-stress)). The answer is cached in `--stress-cache DIR`
(default `<out.wav folder>/.stress/`), so a rerun of the line sends no stress request. Words the
server is unsure of are printed on every run, cached or not, as
`check: <word> (<source>, conf <conf>)` on stderr. No stress source (or a missing key) stops the line with
exit 2 and the fix, ending `or pass --no-stress to voice this line without stress marks`.
`--no-stress` voices it unmarked and warns
`warning: --no-stress: this Bulgarian line goes to the voice without automatic stress marks`
(marks you or the lexicon put in stay).
Other languages are never stressed.

## Backends and status

- `--backend auto`: `GEMINI_API_KEY` set selects `gemini`, otherwise `vertex`. The log line
  names the backend that ran.
- **Vertex AI** (`aiplatform.googleapis.com`): verified end to end on 2026-10-23. In the probe the
  same 31-character line came out 2.60 s at -17.6 dB with the default style, and 5.68 s at
  -25.1 dB with the style "Whisper very slowly, with long pauses between words." So the style
  field is applied and is not read aloud.
- **Gemini API** (`generativelanguage.googleapis.com`, API key): `--gemini-transport
  interactions` (default) posts to `/v1beta/interactions`. `--gemini-transport generate` posts the Vertex body,
  without its cost labels, to `:generateContent`. Both are covered by unit tests of URL, header, body and answer
  parsing, and neither has been run live with this plugin yet. Vertex ignores the flag.
- On the Interactions transport, `tts.py` sends no temperature and no seed. The log prints
  `temperature=- seed=-`, takes are labelled `take N`, and a stderr note says so on every
  run unless both `--temperature` and `--seed` are negative (the defaults are not). Pitch
  stability then rests on the takes picked by pitch (`--takes`).

### Gemini API key path: what to check first

The default is the Interactions API. If it fails, try `--gemini-transport generate`. There, check these first:

1. An HTTP 400 that names `speech_metadata`: the endpoint does not take the field in this
   form.
2. A line much longer than its seconds-per-character estimate, or one that starts with words
   of the style: the style was read aloud.

The Interactions body carries no temperature or seed, so the log prints `temperature=- seed=-`
and takes are labelled `take N`.

Vertex AI has no Interactions API for TTS: it answers 400 `Unsupported model interaction: gemini-3.8-flash-tts`. On Vertex, TTS goes only
through `:generateContent`. By ear, the voice is the same on both.

## Credentials

- **Gemini API:** the key is read only from `GEMINI_API_KEY`. It is sent only in the
  `x-goog-api-key` header, never in a URL query, never in a log line or an error message.
- **Vertex AI:** `GOOGLE_APPLICATION_CREDENTIALS` (a service account key file) if set, else
  Application Default Credentials. Scope `https://www.googleapis.com/auth/cloud-platform`.
  `GOOGLE_CLOUD_PROJECT` (or `--project`) is required; without it `tts.py` exits 2.
- **More than one key file to choose from:** do not pick one. List the candidates, ask
  which to use, then set `GOOGLE_APPLICATION_CREDENTIALS` to it.
- **Prefer a service account key.** With a key, user ADC is not used. Without one, `tts.py`
  falls back to user ADC (`gcloud auth application-default login`), and an expired user ADC
  breaks TTS in the middle of a batch.
- **Check before generating:** `tts.py --check-credentials` prints only the backend and the
  credential type. Expected lines:
  - `gemini api key: set`
  - `google.oauth2.service_account.Credentials <service account email>`: a key file is used.
  - `google.oauth2.credentials.Credentials user ADC`: no key file; user ADC is used.
- Never print tokens or keys, and never paste them into a chat or a report.

## Models and locations

- `gemini-3.8-flash-tts` on Vertex AI works in location **`global`**. In `us-central1` the
  model is absent and the call returns 404.
- Availability per location changes. On 2026-10-06 `gemini-3.1-flash-tts-preview` existed
  only in `us-central1`, while `gemini-2.5-pro-tts` and `gemini-2.5-flash-tts` were in
  `global`. If a model returns 404, try `global` and the other location before you change
  the model.
- Model ids seen: TTS `gemini-3.8-flash-tts` (current default), `gemini-3.1-flash-tts-preview`
  (older), `gemini-2.5-pro-tts`, `gemini-2.5-flash-tts`; transcription `gemini-2.5-pro`
  (Vertex, the `transcribe.py` default) and `gemini-3.8-flash` (worked with an API key).
- `gemini-3.8-flash-tts` speaks faster than `gemini-3.1-flash-tts-preview`. Thresholds
  measured on one model do not carry over to another.

## Request

Vertex AI and `--gemini-transport generate` send the same body, plus the
[cost labels](#cost-labels-vertex-ai) on Vertex; the URL and the auth header differ too. The
default Gemini API transport sends the Interactions body below.

- Vertex AI: `POST https://aiplatform.googleapis.com/v1/projects/{project}/locations/{location}/publishers/google/models/{model}:generateContent`,
  header `Authorization: Bearer <token>`.
- Gemini API, `--gemini-transport generate`: `POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`,
  header `x-goog-api-key`.

```json
{"contents": [{"role": "user", "parts": [{"text": "…", "speech_metadata": {"style": "…"}}]}],
 "generationConfig": {"responseModalities": ["AUDIO"],
   "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Algieba"}}},
   "temperature": 0.3, "seed": 1}}
```

- The answer is in `candidates[0].content.parts[0].inlineData` (`data`, `mimeType`). The mime
  type is `audio/wav` or raw L16 with `rate=` in it. `tts.py` writes it as a 24 kHz mono
  16-bit wav. Vertex returned 24 kHz wav when measured.
- `tts.py` calls the REST API directly. That keeps it free of SDK dependencies and puts the
  exact body in one place for both backends. Older notes said the `google-genai` SDK had no
  `speech_metadata` field; current SDK versions have `Part.speech_metadata` and send it to
  both backends, so the SDK is an option too.
- Negative `--temperature` or `--seed` omits that field from the body.
- Gemini API, Interactions (default): `POST https://generativelanguage.googleapis.com/v1beta/interactions`,
  header `x-goog-api-key`, the model in the body, not the URL:
  ```json
  {"model": "gemini-3.8-flash-tts",
   "input": [{"type": "user_input", "content": [{"type": "text", "text": "…",
     "annotations": [{"type": "speech_metadata", "style": "…"}]}]}],
   "response_format": {"type": "audio"},
   "generation_config": {"speech_config": [{"voice": "Algieba"}]}}
  ```
  The answer is in `steps[0].content[0]` (`data`, `mime_type`): wav or raw L16 at 24 kHz.
  `tts.py` takes the first audio item of any step. This body has no temperature or seed.

## Cost labels (Vertex AI)

`tts.py` and `transcribe.py` add `labels` next to `contents` in every Vertex request, and Cloud Billing can split the
spend by them:

```json
"labels": {"app": "web-shop", "feature": "narrated-video", "env": "dev", "user": "jane"}
```

- `app` is the git repository of the current directory: its name in the `origin` URL, else the folder of the main
  checkout (never a worktree's), else `unknown`. So run the scripts from the project the video is for.
- `user` is the login name on the computer. The labels go only to the Cloud project that pays for the call.
- Google accepts lowercase letters, digits, `-` and `_`, at most 63 characters, and at most 1000 different values per key
  for a whole billing account. So no value may be a date, a run, a file or a line id.
- The Gemini API (an API key) has no labels, so none are sent there.

## What the model reads aloud

- **The text is spoken verbatim.** Every word, symbol and instruction in it is read aloud.
  Only the tags `<breath>`, `<laugh>` and `<short pause>` are allowed in the text.
- **The style goes in `speech_metadata.style` of every part**, never in the text. A style
  written before the text is read aloud: a 38-character line came out 11 s instead of 3.2 s.
  On an older model a prefixed instruction once made a 5–6 s line 9.4 s long. Elsewhere a character description in the text was read aloud and made a 2 s line 15–23 s long.
- Detect a style read aloud by duration: the line is several times longer than its
  seconds-per-character estimate.

## Style

The default style is one light style for every line. `{language}` is filled from `--language`:

> Light, bright, friendly and natural speaking voice of a native {language} speaker, like a
> helpful colleague showing a new tool. Normal lively conversational pace, the same on short
> titles and long sentences. Not dramatic, not deep, not dark, not booming, no announcer
> voice, no suspense, no long pauses. Natural everyday pronunciation and stress.

It was chosen by ear from several samples. "Not deep, not dark, no announcer voice" is there
because those were the failures heard on short titles. `--style` replaces it. Keep one style
for the whole video; a different style per line makes the voice jump.

## Stable pitch and tempo

- **The problem:** short titles came out low and dark or high (median F0 from 82 to 240 Hz,
  against about 120 Hz on long lines), and the tempo jumped from line to line. Neither the
  style text nor a lower temperature alone prevented it.
- **Temperature and seed:** on Vertex AI and `--gemini-transport generate`, `tts.py` sends
  `temperature=0.3` on every request, and `--seed` (default `1`) is the seed of the first take:
  a long line's single request gets seed `1`, the 6 takes of a short line get seeds `1` to `6`
  (`seed` to `seed+5`). The Interactions transport sends neither;
  there only the takes picked by pitch keep the voice steady.
  The seed is accepted but is best effort: the same seed gives a similar take, not the same
  one. In a sample on Vertex, 1 of 7 lines came out byte-identical. It narrows the spread
  between takes; it does not make them deterministic.
- **Takes for short lines:** a line of up to 45 characters gets 6 takes (seeds `seed` to
  `seed+5`). Long lines vary less and get 1 take. `--takes N` overrides both.
- **The kept take** is the one whose median F0 is nearest the reference: `--target-f0`, else
  `voice_f0[voice]` from the lexicon (default `{"Algieba": 120.0}`), else the median of the
  takes themselves. 120 Hz is the Algieba median measured on long lines with the default style.
- **Distance in semitones:** `abs(12 * log2(f0 / ref))`, so an octave up and an octave down
  weigh the same.
- **F0 measurement:** autocorrelation on voiced 40 ms frames with a 20 ms hop, search range
  70–300 Hz (fits most adult voices), RMS gate 0.02, peak ratio above 0.45. A take with fewer
  than 5 voiced frames counts as unvoiced and is ignored.
- The log lists every take's F0 and the kept one, for example
  `takes [seed 1: 121 Hz, seed 2: 96 Hz, …] kept seed 1`, or `take 1`, `take 2` … on the
  Interactions transport.
- **Check:** every line should be within 3 semitones of the reference. Redo a drifted long
  line with `--takes 4`, a drifted short one with `--takes 6 --seed 7`.

## Trim and loudness

Both are off by default, so a run without them writes the take as it came, at 24 kHz, and the
seconds-per-character numbers below stay comparable. Use them when lines are joined back to back
into one track, where the silence each take carries at its ends adds up and lines differ in level.

- `--trim` cuts the silence at both ends with ffmpeg:
  `silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.04,areverse,silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.08,areverse`.
  It keeps 40 ms before and 80 ms after the speech, so the decay of the last word survives.
- `--loudnorm LUFS` (`0` = off) normalises the line with `loudnorm=I=<LUFS>:TP=-1.5:LRA=11`;
  `-16` gives every line the same loudness before the mix.
  ffmpeg takes targets from -70 to -5 LUFS only; any other value except `0` exits 2 before
  any request.
- With either flag the chain runs once, on the kept take, after the pitch picker has measured
  the raw takes, and the output is 48 kHz mono 16-bit. Order: trim, then loudnorm.
- They need `ffmpeg` on `PATH`; without it `tts.py` exits 2 with a hint before any request.
- The log line names the chain in `post=`: `post=trim,loudnorm-16`, `post=trim`,
  `post=loudnorm-16`, or `post=-` without either flag. The duration and seconds per character
  are measured after the chain, so a trimmed line reads shorter than the raw take.
- Edge fades against clicks at the joins are not done here; they belong to the step that joins
  the lines.

## Rate limits and retries

- Many parallel requests get HTTP 429 (seen on Vertex with 6 processes in parallel). Keep at
  most 3 requests open in total: long lines with `xargs -P 3`, then short lines (6 takes each)
  with `xargs -P 1`, while `tts.py --parallel 3` sends one line's takes 3 at a time.
- `tts.py` retries on 408, 429, 500, 502, 503 and 504, up to 6 tries, with a backoff of
  `3 * 2^i + random` seconds and a 180 s timeout per request.
- An answer without audio is retried too. The message names the reason the API gives
  (`status` on the Interactions transport, `finishReason` or `blockReason` on `:generateContent`) and
  the first 200 characters of any text part, so a refusal or a filter shows in the log.
- An empty input text exits 2 with a message; it is not sent.

## Cut-off lines and duration estimates

- A cut-off line is shorter than it should be. Watch the seconds per character in every log
  line.
- Thresholds depend on the model, the voice and the language. On `gemini-3.1-flash-tts-preview`
  normal lines were 0.08–0.12 s/char, and a line under 0.075 was regenerated (one line came
  out 1.9 s at 0.064 s/char and 2.8 s on retry). These do not apply to `gemini-3.8-flash-tts`,
  which is faster.
- On `gemini-3.8-flash-tts`, one 115-character line on 2026-10-06: Algieba 8.6 s (0.075),
  Sulafat 9.4, 8.4 and 8.9 s (0.082, 0.073, 0.078), Charon 8.7 and 7.4 s (0.075, 0.065).
  Algieba and Sulafat 8.9 s were on Vertex AI; the other takes went through the Gemini API.
- Until you measure a threshold for your setup, listen to every line under 0.065 s/char and
  regenerate it when the end is cut. A very short title can be 0.2 s/char; that is normal.
- **Estimate the length before recording:** 88 lines with Algieba were 6451 characters in
  458.6 s of audio, that is 0.071 s/char or 14 characters per second. Add about 1.5 s per line
  of video overhead for actions and pauses (a 42-line video was 432.8 s of video for 368.1 s of
  audio). Another plan estimated 3215 characters at 0.075 s/char plus 0.9 s for each of 36
  pauses, about 4 minutes. Lines of 5–15 s each work well.

## Checking a line

- The pitch picker cannot hear a wrong word. Check every line with a known misreading, or
  every line of an important video, with `transcribe.py`:
  ```
  transcribe.py [--backend auto|gemini|vertex] [--model ID] [--language TAG] [--voice NAME]
                [--lexicon FILE] [--target-f0 HZ] [--project ID] [--location LOC] <wav>...
  ```
  Pass the same `--voice`, `--lexicon` and `--target-f0` you gave `tts.py` (`$T` is
  `${CLAUDE_PLUGIN_ROOT}/shared/scripts`), so the semitones
  are measured against the same reference:
  ```bash
  "$PY" "$T/transcribe.py" --language <tag> --voice <voice> --lexicon <lexicon.json> "$VIDEO_DIR"/audio/<id>.wav
  ```
  It uses the same backend and credentials as `tts.py` (default model `gemini-2.5-pro`) and
  prints per file the median F0, the semitones from the reference, the tail level in dB and the
  transcript.
- The prompt asks for an exact transcription, word by word, in the given language, without
  correcting or normalising words, with temperature 0. So it writes the word actually spoken.
- A cut-off line also ends in silence, so a quiet tail alone proves nothing. Compare the
  transcript with the text.
- A wrong take: generate it again with another `--seed`.
- **A local Whisper-type transcriber invents text on silence, music and noise** with full
  confidence (no-speech probability 0.0), typically the language's video outros („subscribe“,
  „thanks for watching“; Bulgarian examples in languages.md). To prove a stretch has no speech,
  transcribe in 6 s windows, drop a segment that ends after the file ends, treat only a
  whole-text match with the language's known outro list as a likely invention and listen to
  that window before calling it empty, and mix a known line over the first window as a
  positive control (it must be heard, or the check is deaf).
- **No transcriber hears stress or a dropped ending** reliably (a short phrase came back as one
  word; a missing article needed an ear). For stress and endings make 2–3 takes and let a
  person pick by ear on one page; the transcript only proves the words.
- A local Whisper-type transcriber writes spoken numbers as digits, so „twenty-five“ and
  a digit-by-digit reading („two five“) look the same. When the difference matters, check it by ear.

## Voice choice

- The default voice Algieba was chosen from a comparison of 8 prebuilt voices, at a normal
  conversational tempo, not slow. An older default was Sulafat. `--voice` picks another one.
- A new voice needs its own reference F0: measure the median on a few long lines with
  `transcribe.py` and put it in the lexicon's `voice_f0`, or pass `--target-f0`.

## Report from the log

Report the voice and the model from the code or the run log, never from memory. Once a report
named a voice that the script did not use. Every output writes one line on stdout, kept in
`audio/<id>.log`:

```
<out>: backend=<b> model=<m> location=<l|-> voice=<v> style=<first 30 chars>… temperature=<t> seed=<s>[ takes [<label>: <f0> Hz, …] kept <label>] post=<chain|-> <d>s audio, <n> chars, <x>s/char, generated in <y>s
```

`<label>` is `seed <n>` on Vertex AI and `--gemini-transport generate`, `take <n>` on the
Interactions transport; a take with too few voiced frames shows `unvoiced` instead of Hz. A short
line through each, the first with `--trim --loudnorm -16` (the format only; durations and times
are illustrative, not measured):

```
audio/s01.wav: backend=vertex model=gemini-3.8-flash-tts location=global voice=Algieba style=Light, bright, friendly and na… temperature=0.3 seed=1 takes [seed 1: 240 Hz, seed 2: 82 Hz, seed 3: 122 Hz, seed 4: 200 Hz, seed 5: 90 Hz, seed 6: 160 Hz] kept seed 3 post=trim,loudnorm-16 0.62s audio, 6 chars, 0.103s/char, generated in 4.1s
audio/s02.wav: backend=gemini model=gemini-3.8-flash-tts location=- voice=Algieba style=Light, bright, friendly and na… temperature=- seed=- takes [take 1: 240 Hz, take 2: 82 Hz, take 3: 122 Hz, take 4: 200 Hz, take 5: 90 Hz, take 6: 160 Hz] kept take 3 post=- 0.84s audio, 6 chars, 0.140s/char, generated in 3.8s
```
