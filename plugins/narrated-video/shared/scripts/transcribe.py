#!/usr/bin/env python3
"""Transcribes wavs with Gemini and prints pitch and tail level, to check what the voice really said.

Usage: transcribe.py [--backend auto|gemini|vertex] [--model ID] [--language TAG] [--voice NAME]
                     [--lexicon FILE] [--target-f0 HZ] [--project ID] [--location LOC] <wav>...
The pitch picker cannot hear a wrong word, so a line with a known misreading is checked here.
"""
import argparse
import base64
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tts  # noqa: E402

MODEL = "gemini-2.5-pro"
TIMEOUT = 120
PROMPT = ("Transcribe this speech exactly, word by word, in {language} and its usual script. Do not correct or "
          "normalise words: if the speaker says a different word than expected, write the word actually spoken. "
          "Output only the text.")


def request_body(wav_bytes, language):
    data = base64.b64encode(wav_bytes).decode()
    parts = [{"text": PROMPT.format(language=language)},
             {"inline_data": {"mime_type": "audio/wav", "data": data}}]
    return {"contents": [{"role": "user", "parts": parts}], "generationConfig": {"temperature": 0}}


def tail_db(pcm):
    x = tts.np.frombuffer(pcm, dtype=tts.np.int16).astype(tts.np.float64) / 32768
    t = x[-int(tts.RATE * 0.25):]
    return 20 * math.log10(max(float(tts.np.sqrt(tts.np.mean(t ** 2))), 1e-9)) if len(t) else float("-inf")


def pitch_field(f0, ref):
    """Median F0 and, when a reference pitch is known, its distance in semitones."""
    if not f0:
        return "f0=unvoiced"
    return f"f0={f0:.0f} Hz ({tts.semitones(f0, ref):+.1f} st)" if ref else f"f0={f0:.0f} Hz"


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Transcribe wavs and print their pitch and tail level.")
    tts.add_backend_args(p)
    p.add_argument("--model", default=MODEL)
    p.add_argument("wavs", nargs="+")
    return p.parse_args(argv)


def main(argv=None):
    a = parse_args(argv)
    if tts.np is None:
        tts.fail(tts.NUMPY_HINT)
    backend = tts.resolve_backend(a.backend)
    _, voice_f0 = tts.load_lexicon(a.lexicon)
    ref = a.target_f0 or voice_f0.get(a.voice)
    url, headers = tts.connect(backend, a.model, a.project, a.location)
    cost = tts.cost_fields(backend)
    for w in a.wavs:
        data = Path(w).read_bytes()
        # The pitch and tail measures assume 24 kHz mono s16; any other wav is converted first.
        pcm = tts.to_pcm(data, "audio/wav")
        text = tts.send(url, headers, {**request_body(data, a.language), **cost}, tts.parse_text, TIMEOUT)
        print(f"{Path(w).stem}: {pitch_field(tts.take_f0(pcm), ref)} tail={tail_db(pcm):.0f} dB | {text}")


if __name__ == "__main__":
    main()
