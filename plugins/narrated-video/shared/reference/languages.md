# Language tuning

The defaults speak `en-US`. Any language Gemini TTS supports works the same way. This page
says what to tune per language, then walks through Bulgarian as a worked example, because
every lesson here was first learned on Bulgarian narration.

## What to set per language

- `"language"` in `beats.json` (a BCP 47 tag such as `de-DE`). It sets the browser locale for
  the recording. Pass the same tag to `tts.py --language` and `transcribe.py --language`;
  `tts.py` fills it into the default style ("a native {language} speaker").
- **A lexicon** (`--lexicon FILE`) for words the voice says wrong:
  ```json
  {"spoken": {"word": "spoken form"}, "voice_f0": {"Algieba": 120.0}}
  ```
  `spoken` replaces whole words (Unicode-aware word boundaries) in the text sent to TTS only.
  Subtitles keep the text from `beats.json`. `voice_f0` is the reference pitch per voice for
  the take picker. Without a lexicon there are no replacements and the table is
  `{"Algieba": 120.0}`.
- **`say` on a beat** when the screen text reads badly aloud: keyboard shortcuts, slashes,
  symbols, abbreviations. The voice says `say`; the subtitles show `text`.
- **Duration numbers.** Seconds per character differ by language and voice. Measure your own
  on the first batch: total characters against total seconds in the logs.
- **The final check** looks for UI strings in the wrong language, for example an untranslated
  button in a localised app.

## Fixing a misread word, in order

1. Mark the stress or the spelling in the lexicon, if the language has a way to write it.
2. Change the wording around it. A word in quotes alone can be misread, while "the button
   labelled X" gives the model more context.
3. Use `say` with a different word.
4. Check with `transcribe.py`, since the pitch picker cannot hear a wrong word. Regenerate a
   wrong take with another `--seed`.

## Homographs

A homograph is spelled like another word and differs only in stress or meaning, so no
whole-word lexicon entry can be right for both. An automatic stress dictionary leaves such
words unmarked and the model guesses; in Bulgarian „коси“ (hair, or mows) and „листа“ (the
leaves, or the sheet) were misread this way. Do not put a homograph in the lexicon. Mark it in
the one sentence that has it, with the spoken form in that sentence only (`{"text", "tts"}` in
a pitch storyboard, `say` on a tutorial beat), e.g. „Дядо косѝ тревата с коса̀.“, or rephrase
the sentence. A stress fix must also reach the voice cache: a tool whose cache key was the
text before the lexicon kept the old, wrong take after the fix. The `pitch-video` cache key is
the text after the lexicon, so a lexicon change regenerates exactly the lines it changes; with
any other cache, delete the cached take of a fixed line.

## Worked example: Bulgarian

Measured with voice Algieba, model `gemini-3.8-flash-tts`, in 2026-10, on Vertex AI unless a
line says otherwise. The
lexicon is `shared/examples/lexicon-bg.json`; pass it with
`--language bg-BG --lexicon "${CLAUDE_PLUGIN_ROOT}/shared/examples/lexicon-bg.json"`.

### Stress marks

- Bulgarian does not write stress, and the voice sometimes stresses a word wrong or reads it
  as another word. The lexicon adds the combining grave accent U+0300 after the stressed
  vowel; the voice follows the grave and ignores the acute U+0301. It changes nothing visible
  in the subtitles, because the lexicon touches the TTS text only.
  - „Импорт“ → „Импо̀рт“. Without the mark the model read it as the English word.
  - „Регистри“ → „Регѝстри“. Without the mark it sometimes said „Регистрирай“, a different
    word.
- A stress mark helps but does not guarantee. With the mark, 1 of 4 takes still said
  „Регистрирай“. With the mark and without the quotes around the word, 1 of 3 did.
- A wording change worked where the mark alone did not: „бутонът с надпис „Регистри““ (the
  button labelled …) instead of „бутонът „Регистри““ (the button …).
- Check such lines with `transcribe.py --language bg-BG`; it writes the word actually spoken.
- **The mark must stay a combining character after the vowel** (U+0300 grave, not U+0301 acute).
  Bulgarian „ѝ“ and „ѐ“ also exist as precomposed letters (U+045D, U+0450); a copy-paste or a
  retyped text turns the combining form into them, the voice ignores them, and one take was
  lost that way. Let the tools add the marks ([Automatic stress](#automatic-stress)); never
  paste marked text from a terminal or a report. When you must write a marked `tts` yourself, write
  it from the stress tool's output in a short script step (NFD, then assert no U+045D/U+0450), not
  through an editor: an editor's search for a marked word also failed to match the file once the
  letter had been precomposed. `tts.py` replaces exactly these letters in the
  text it sends, after the lexicon:
  U+045D → „и“ + U+0300, U+0450 → „е“ + U+0300, and the capitals U+040D → „И“ + U+0300,
  U+0400 → „Е“ + U+0300, and prints one `note:` line on stderr with the count. pitch-video's
  `build.py` does the same before the take's cache key, so both forms share one take, and prints
  one line per changed sentence. It does not NFD-normalise the whole text: that also splits „й“
  into „и“ + U+0306. Text sent to TTS by any other tool still needs the check by hand.
- A local Whisper-type transcriber's Bulgarian inventions on quiet stretches, music and game
  sound: „Абонирайте се!“, „Музиката“, „Събваща на екран!“. It heard „Грижа ме е“ as „Грижаме“
  and could not tell „деца“ from „децата“: stress and endings are checked by ear.

### Automatic stress

- Every Bulgarian line goes through bg-stress before TTS: `tts.py` with a `bg` language tag
  (`bg`, `bg-BG`, `BG_bg`), and pitch-video's `build.py` for a storyboard whose `language` is
  Bulgarian. The order is: the lexicon, the precomposed ѝ/ѐ split, acute U+0301 → grave U+0300,
  then the grave marks of the stress source (below). The lexicon's own marks and the ones you write reach the server
  as given and are kept: a word you marked keeps exactly your marks, also where the server drops
  them (it drops the mark of a one-vowel word: „сѐ“ came back „се“) or puts its own. The marks
  go to the voice only; subtitles and captions keep the text.
- Only a cache miss needs a stress source, tried in this order: `BG_STRESS_URL` in the
  environment, plus `BG_STRESS_API_KEY` unless the server is local (127.0.0.1, localhost, ::1);
  the bg-stress plugin installed (the client of a private server, so most readers do not have it),
  from which the address and the key login are read; the
  bgm-stress plugin installed (`$BGM_STRESS_CLIENT` overrides where its `stress.py` is), which
  runs the public bgmstress model locally through `uv`. Without any, the command stops with exit 2
  before any TTS request and prints what to set.
- The bgmstress model has no dictionary and decides every word from the sentence. It writes
  numbers, dates and units as words for the voice („7 часа“ → „сѐдем часа̀“), keeps your marks,
  and is weaker than the bg-stress server on homographs whose meaning lies outside the sentence
  („нямам па̀ра“ for пара̀): listen to them, and mark them in the spoken text. Its unsure words come
  back as checks with source `model`.
- Answers are cached locally, one file per text (`tts/stress/` next to a storyboard, `.stress/`
  next to a `tts.py` output), so a rebuild sends no request for an unchanged line. A server
  model change needs the cache folder deleted.
- The server marks some words with low confidence: homographs and unknown words under 0.7. These
  come back as `stress check:` (pitch) or `check:` (tutorial) lines; listen to them. A pitch build
  prints them only when the server answered now: on a cache hit it prints none, and
  `film_lint.py` lists them from the cache. Fix a wrong
  one in the spoken text only (`tts` in a pitch storyboard, `say` on a tutorial beat).
- „дали“ is always a check word, because the server swaps it both ways with full confidence: it
  marked the particle „Питайте далѝ има…“ and the verb „Те ми да̀ли пари“ (2026-10-29). A „да̀ли“
  gets the pitch hint „дали marked да̀ли; if it is the verb, mark далѝ“, a „далѝ“ a plain
  `check: дали (homograph, conf 1.00)`. Write the right one yourself: the particle „да̀ли“, the
  verb „далѝ“. A „далѝ“ you marked is not listed again; a „да̀ли“ always is.
- A narration is mostly in the third person and the present tense, so check verb homographs against
  that: the server marked „търсѝ“ (the imperative) at confidence 0.995 where the narration meant
  „тъ̀рси“ (looks for). Write the stress you mean in the spoken text; a confidence score does
  not settle it.
- Other wrong homographs come with full confidence and no check line (pitch: „върху звука̀“), so a
  check list of 0 words does not mean every stress is right: listen to the lines whose meaning
  turns on one word, and check them with `transcribe.py --language bg-BG`.
- The tutorial `tts.py` log line ends with `stress: <n> marks, bg-stress` (`bgm-stress` for the local model, or `cached`), or
  `stress: off (--no-stress)`: the marks in the text the voice got.
- Opt-out, loud, for a draft while the server is down: `tts.py --no-stress`, `build.py
  --no-stress`, or `"stress": false` in a pitch storyboard. Homographs are then misread.

### Spoken variants with `say`

- „Ctrl и V“ is said as „Контрол и V“.
- „Печат / PDF“ is said as „Печат или PDF“: a slash is read badly or not at all.

### Abbreviations spelled out

- An abbreviation the viewers say as a word in full is spelled out in `say`, with the right
  article and case for the sentence. The narration said „изкуственият интелект“ (the
  artificial intelligence) instead of „ИИ“. The subtitles keep „ИИ“.
- The short form stays only inside a quoted button or label name, because the viewer sees
  that label on screen.
- Domain abbreviations that viewers themselves read letter by letter stay as written. The
  model read those well.

### Bulgarian duration numbers

- 88 lines: 6451 characters in 458.6 s, that is 0.071 s/char (14 characters per second).
- One 115-character line on 2026-10-06: Algieba 8.6 s (0.075 s/char) and Sulafat 8.9 s on
  Vertex AI; Sulafat 8.4 and 9.4 s and Charon 7.4 and 8.7 s through the Gemini API.
- Listen to every line under 0.065 s/char. A short title can reach 0.2 s/char; that is normal.
- Algieba's median F0 on long lines with the default style: about 120 Hz. Short titles without
  the takes ranged from 82 to 240 Hz.

### Slide fonts

One owner disliked the "cursive" Bulgarian forms of т, д and others that fonts with a Bulgarian
`locl` feature draw. Turn that feature off in the slide theme's `fontFeatures` (for example
`"fontFeatures": "'locl' 0"`) and check one slide with those letters before the round.

### Style

The default style was chosen by ear on Bulgarian lines, filled as "a native Bulgarian (bg-BG)
speaker". Its wording ("not deep, not dark, no announcer voice") targets the failures heard on
short Bulgarian titles. Keep it in English; the style is an instruction, not narration.
