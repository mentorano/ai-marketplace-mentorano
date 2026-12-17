---
name: bgm-stress
description: Use when Bulgarian text needs stress marks (when the bg-stress plugin is installed, that one goes first, unless the user asks for the local or offline model) — for TTS, narration, a reading aid or a check of where the stress falls — e.g. "stress-mark this Bulgarian text with the local model", "bgmstress", "offline stress marks", or before Bulgarian text goes to a voice that misreads words such as ча̀са / часа̀. Runs the public bgmstress model (CPU, MIT) through uv; never place the marks by hand.
---

# Stress marks for Bulgarian text with the bgmstress model (bgm-stress)

The model [`monydochev/bgmstress`](https://huggingface.co/monydochev/bgmstress) puts the stress
on every Bulgarian word of two or more syllables. It reads the whole sentence, so the neighbours
decide between ча̀са and часа̀, and it has no dictionary. It runs on a CPU (milliseconds per
sentence) and works offline once the 18 MB model is downloaded. MIT license; the model is part of
the Glas BG project of BRAIN++.

**Never place stress marks yourself.** Guessed marks look right and are wrong on exactly the words
that matter. Run the script; if it fails, say so.

## Run it

```bash
python3 <skill dir>/stress.py "Срещата е в 7 часа."          # Срѐщата е в сѐдем часа̀.
python3 <skill dir>/stress.py --json < text.txt               # one JSON object: text and words
python3 <skill dir>/stress.py --style plus "Той ще говори."   # '+' before the stressed vowel
```

- Text from the argument, else stdin. `--style grave` (U+0300, default), `acute` (U+0301) or
  `plus`.
- Plain output: the marked text on stdout, and on stderr one `check: <word> (model, conf <c>)`
  line for each word whose stressed vowel has a probability under 0.7. Show those words to the
  user; they are the likely mistakes.
- `--json`: `{"text", "words": [{"word", "idx", "source", "conf"}]}`, `idx` the stressed vowel
  (0 = first), `source` `model`, `given` (the author's mark) or `fixed` (a word the number
  normalizer wrote), `conf` the model's probability for that vowel.
- Exit 0 done; 1 the model run failed (the reason is on stderr); 2 no text, or no way to run the
  model.

## What it needs

- **uv** (`brew install uv`, or the installer at https://docs.astral.sh/uv/). The script runs
  `uv run --isolated --no-project --no-config --with "bgmstress @ <wheel>"`, so no `.venv` or uv
  config of the folder it runs in reaches the model. The wheel and the model are pinned to one
  Hugging Face commit; the wheel's own dependencies (`numpy`, `onnxruntime`, `huggingface_hub`)
  are not pinned and resolve to their newest compatible versions. The
  first run installs the wheel and downloads the model (a few seconds); later runs use uv's and
  Hugging Face's caches.
- **Without uv:** `pip install "bgmstress @ <wheel URL from stress.py>"` in a Python 3.10+
  environment, then set `BGM_STRESS_PYTHON` to that environment's `python`.
- A warning about unauthenticated Hugging Face requests on the first run is harmless; an
  `HF_TOKEN` in the environment is used if it is there.

## What it changes and where it errs

- **Numbers, dates, times, units and abbreviations are written out as words**, the way they are
  read („в 7 часа“ → „в сѐдем часа̀“). For a voice this is what you want; for a caption, keep the
  original text.
- **The author's marks win on a word with one mark:** a word marked once (grave or acute after the
  vowel, or `+` before it) is kept. A word with two marks can come back with the model's single
  mark instead („сѐвероизто̀к“ → „североѝзток“), so read such words in the output. Mark a word the
  model gets wrong and run it again. narrated-video puts the author's marks back by itself.
- **Weak spots:** homographs whose stress depends on meaning outside the sentence (нямам па̀ра /
  пара̀), rare names, Latin-script words (left unmarked). One-syllable words get no mark.

## Credits

Model and package: [monydochev/bgmstress](https://huggingface.co/monydochev/bgmstress) (MIT),
trained on BRAIN++, the Bulgarian AI Factory, as part of
[Glas BG](https://brainplusplus.bg/bg/glas-bg/).
