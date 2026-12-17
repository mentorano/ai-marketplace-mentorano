# The story: structure, length, tone, narration

What one project taught: about a dozen narrated presentation, concept and trailer videos of a web
app, made with this flow in 2026-10. "The source" below is that project. Numbers keep their
conditions.

## Structure

A **presentation** of one app or feature, in this order (the order the source's approved
videos used):

1. **Hook**: one sentence, a question or a situation, over the live app.
2. **Title** slide.
3. **Goal**: what the user gets from it, what problem it solves.
4. **How it works**: the main loop, on screen; on a phone too if it runs on one.
5. **What makes it fun** (or what makes it good): effects, streaks, the moment that lands.
6. **Mistakes**: what happens on a wrong move, and how the app helps.
7. **Progress**: rewards, levels, what the user sees over time.
8. **What next**: one sentence.

Rules that came from the owner's reviews:

- **Each idea once.** No "in the next five minutes you will see", no repeats. Before a new line
  goes to TTS, search its content words in the three segments on each side and in the slide texts:
  one owner caught the same phrase a third time, and another twice in two lines.
- **A story, not a list.** One thread with a reason to care beats a tour of features.
- **First person**, a presenter showing their own product: "I will show you…".
- **Mostly live picture** with the app's sound. About 3 slides in a presentation: title, goal,
  end. Everything said is shown at the same moment: a caption on every sentence, an arrow where
  it helps. Right = `"kind": "ok"` (green), wrong = `"kind": "bad"` (red).
- **The caption style is the owner's choice per film.** The presentations above kept a caption on
  every sentence and on every pause. A long narrated trailer for adults dropped them all: no
  captions of the app's own lines, no "Listen — …" notes, the picture and the voices carry the
  meaning. Ask at the start; [editing.md](editing.md) has the rules that film's owner set, the
  strongest being "every word on screen is spoken". `check.py` still fails a `{"pause"}` without a caption; in
  that style give the app's line a voice-free stretch instead (`pre`, `post`, `secs`), or report
  that NOT OK as expected.
- **Facts checked against a source** before they are said: a level, a rule, a figure.
  The video repeats them to an audience that will check. For a regulated domain (health, law,
  finance) keep a table: the phrase, the line of the official source, OK / wrong / not in the
  source, the replacement.
- **A banned term is audited in four places at once** (a competitor, an old product name): a
  transcript of the whole film, the script data, the slide sources (code comments too) and frame
  sheets at one frame per second with small text zoomed in. Report the explicit mentions apart
  from the indirect ones (an icon, a label, a logo in a picture).
- **Compliance claims** (data protection, safety, a certificate) appear once, in plain words; a
  regulation is named only when the owner vetted the claim.
- Captions at the top (`"pos": "tl"` or `"tr"`) when the app has answer buttons or controls at
  the bottom that a caption would cover.

A **trailer or concept video** is built from motion scenes, stills and fast cuts as much as
from live clips: `"vfade": 0` for hard cuts, two narrators in turns, music where the
storyboard asks for it (the title, a wordless montage, the turns, the end card) with its
pauses on the story's turns. Fast montages of 1–1.2 s shots worked as clips (cut them with
ffmpeg first, or as consecutive `clip` segments with `secs`).

## Length

- **Presentation: 2–5 minutes**, as long as there is something to say. The first round of the
  source's videos ran 5 minutes and was judged "long"; the second, at 2:09–2:28, was approved.
- **Trailer or concept: 3–9 minutes** in the source (2:52 to 8:53).
- **Budget the script by characters.** With voice Charon on `gemini-3.8-flash-tts`, one
  115-character line took 7.4 and 8.7 s through the Gemini API (Bulgarian, 2026-10-06), that is
  0.064–0.076 s per character, 13–15.5 characters a second. So a 3-minute video holds roughly
  2300–2800 characters of narration, less the pauses, `pre`/`post` and silent segments.
  Measure your own rate on the first `build.py voice` run: characters against seconds in
  `.md`. Other voices and languages: [tts.md](../../../shared/reference/tts.md#cut-off-lines-and-duration-estimates).
- **Once a cut is approved, its segment lengths are the owner's budget.** Write the length of
  every approved segment down as its `maxSecs` and fit new narration into it: shorten the
  sentence, do not lengthen the scene. In one project a helper let a scene grow from 13 to 27 s
  and the owner sent it back; another segment took 4 takes before one fitted. Count the
  characters before the take; a longer scene is the owner's decision, asked, never assumed.
- `maxSecs` (a number > 0) is the segment's cap. `storyboard.py` warns when the segment's own
  `secs` is over it; the build commands check the real length in whole frames,
  `frames <= floor(maxSecs * fps)`, and name both counts:
  `segment intro: 412 frames (13.73 s) over maxSecs 12 (360 frames at 30 fps)`.

## Tone

Choose the tone for the audience, not for the product.

- A dark trailer (black screens, hits, a menacing line) frightened its audience and was rejected.
  The version they accepted was light (cream paper, white cards), with warm music (piano, strings)
  and a calm voice.
- **No promised numbers.** Do not claim results ("+30 % in a month") the product has not
  measured.
- Say what the thing is in the audience's own words: the names and the levels they use.

Two style texts that worked (the `style` field, kept in English; `{language}` is filled from
the storyboard's `language`):

- `STYLE_PITCH`, the default: "Native {language} speaker. A professional presenter introducing
  their own new product on stage: first person, confident, warm, with energy and a smile in the
  voice, crisp clear diction, normal lively pace. Natural stress. Not a teacher, not slow, not
  a shouting advert."
- Calm, for any audience that should trust rather than be excited:
  "Native {language} speaker. A warm, friendly, trustworthy presenter speaking to a hall of
  teachers: calm, kind, a gentle smile in the voice, clear diction, natural relaxed pace, like
  a colleague sharing something good. Not dramatic, not a movie trailer, not an advert, not
  slow." With it, `"gap": 0.45` between sentences sounded better than the default 0.35.

## Narration

- **Short sentences, spoken words.** Everything in `say` is read aloud.
- **A sentence under about 2 s as a whole segment leaves a hole in the voice**: the segment is
  mostly `pre`, `post` and silence. Lengthen the phrase or join it to the next segment.
  `storyboard.py` warns about a one-sentence segment whose voice it estimates (from the
  character count) at under 2 s.
- **Codes and abbreviations are not read aloud.** A regulation number such as "No. 12-34-5"
  becomes "the new regulation from 2024" in the voice; the code stays on the slide. See
  [languages.md](../../../shared/reference/languages.md#abbreviations-spelled-out).
- `{"text": …, "tts": …}` when the caption and the spoken form differ: a stress mark, a
  phonetic spelling, a symbol said in words. The caption and `.md` show `text`.
- `"oneTake": true` on a segment when its sentences must sound like one breath: one TTS request
  for the whole segment, split at its pauses for the captions; no `{"pause": s}` in it. Rules and
  checks: [build-and-storage.md](../../../shared/reference/build-and-storage.md#takes).
- Sentences the voice or the transcriber keeps getting wrong: rephrase rather than fight them.
  Homographs: [languages.md](../../../shared/reference/languages.md#homographs).
- **No narrator pause over about 1 s inside a segment**: it reads as dead air. Gain screen time with
  words that say what the picture shows ([editing.md](editing.md#the-narration-drives-the-cut)).
- **A summary line names what the user did**, not an object of the scene, and no noun repeats in two adjacent sentences. A wording change took
  more than one round each time: offer the owner two or three options with their syllable cost.
- **A reorder is a script change.** After two segments swap, read the opening of each moved
  segment and of the one after it: "together", "and also", a heading word or a pronoun must follow
  from the new neighbour. One swap left a section heading after its first example and cost a round.
  The order is not in any piece key, so a reorder rebuilds no piece; it does move the music anchors.
- **Fit a segment by its pauses first.** A `{"pause": s}` is its own item, outside every take's key,
  so shortening pauses keeps the takes; rewording makes new ones.
- **A text change before a `sync` item moves the clip.** `sync` keeps the app's moment `lead` s into
  its sentence, so a shorter sentence before it starts the clip later and shortens the piece (by
  0.97 s once), and every later music anchor moves with it. Report the new length.

## Two narrators

- `voice` and `style` per segment; the narrators speak **in turns**, one segment each. The
  source's long trailer used a male and a female voice (Algenib and Kore) over 23 + 25
  segments.
- It is two single-speaker requests in sequence, not a multi-speaker TTS request.
- Keep each narrator's style the same in every one of its segments, so each voice stays
  recognisable. `storyboard.py` warns when `voice` changes inside a run of segments with
  `vfade` > 0: change narrators at a hard cut (`"vfade": 0`), or it sounds like one section
  with two voices.
- A one-narrator presentation kept the same voice (Charon) across all of the source's
  presentation videos, so the series sounds like one presenter.

## One take for a scene

`"oneTake": true` on a segment voices all its sentences in one TTS request, so the narrator
keeps one breath and one melody across the scene (an owner asked for exactly that). Its `say`
holds sentences only: no `{"pause": s}` item (`storyboard.py` rejects one). Captions still
come per sentence; check them in review before you accept the segment.

## Pauses

The narrator stops when something in the app must be **heard**: a character's line, a melody,
a fanfare, a spoken question.

- `{"pause": s}` in `say`. Length = the line or melody + about 0.5 s.
- Put it over the app's sound. `check.py` fails a pause with nothing under it (the app sound
  plus the music more than 25 dB under the voices' median). Music alone passes that rule, but
  then nothing the caption promises is heard.
- Its caption (same index in `caps`) says what is heard: "Listen — the game says it". A note
  (`notes`) over the pause counts as its caption; do not add a second one.
- `sync` can point at the pause: the found moment comes `lead` s (default 0.3) after the pause
  starts. Find the moment in the probe log (if the app logs what it says, search on that), else
  from a transcriber's word times on the recording (pause start = the word's time − `lead`).
  `silencedetect` finds a line only in a quiet recording: under a game's ambience that never fell
  below −40 dB it found none.
- **Avoid two pauses back to back** (the end of one segment and the start of the next);
  `storyboard.py` warns.
- Outside pauses the voice has no hole longer than 1 s; `check.py` measures it.

## Voice first

For a trailer or anything with scenes or music:

1. Write the whole narration, with the segments as they will be, and run `build.py voice`.
   Scenes, stills and recordings need not exist yet.
2. The `.md` and `.timeline.json` give every sentence's exact time. `draft` and `build` keep
   those times, `secs` included.
3. Make the motion scenes to those times (a scene is rendered for exactly its segment's
   length) and cut the music so its pauses fall on the story's turns.
4. Then record, draft, build.

## Checking what is said

- `build.py build --transcribe` transcribes **per segment**, never the whole file: a
  Whisper-type transcriber run on a whole file dropped lines after a loud stretch.
- `check.py --hear` transcribes every pause (with 0.3 s on each side) and prints it next to its
  caption, so a person can compare: what the caption promises must be what is heard there.
- Transcribers mishear names, especially invented ones; that is the transcriber, not the voice.
  Listen before you redo a line.
- A transcriber's word start after a silence is early: one put a word 0.28 s before the voice and
  stretched the first word of a file to 0.00. Take sentence starts from `.timeline.json` or from the
  energy of the voice file; use the transcriber for the words.
- One transcriber tool, given several files at once, wrote all its outputs under the first
  file's name. Transcribe one file per run.

## One file per segment

A long film keeps each segment in its own file, so two people (or two helpers) editing
different segments never merge one shared storyboard; a merged storyboard has lost a top-level
key that way.

```json
{ "segments": { "include": "segments/*.json", "order": "order.txt" }, "voice": "Charon" }
```

- `include` is a glob relative to the storyboard's folder; each file holds one segment object.
  The file name without `.json` is the segment's `id` (letters, digits, `_`, `-`; not `seg-<n>`
  or `music`). An `id` key in the file is optional and must equal the file name.
- `order` is a text file, one id per line, in film order; blank lines and lines starting with
  `#` are skipped. Moving a segment is moving its line.
- `storyboard.py` lists every problem of the pair in one run and exits 2: an id listed with no
  file, a file the order does not list, an id listed twice, an `id` key that differs from the
  file name, a glob that matches no file. A segment error names its file:
  `segments/intro.json: segment.say[1]: …`.
- Every other key stays in the storyboard. A storyboard with a `segments` list works as before.
