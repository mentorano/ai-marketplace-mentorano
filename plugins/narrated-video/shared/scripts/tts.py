#!/usr/bin/env python3
"""Gemini TTS through REST, on the Gemini API (API key) or on Vertex AI (service account or ADC).

Zero-dependency REST keeps the request contract visible: the style goes in speech_metadata, never in the text.
The Gemini API speaks through the Interactions API by default; --gemini-transport generate uses :generateContent,
the same request as Vertex without its cost labels.

Usage: tts.py <in.txt> <out.wav> [--backend auto|gemini|vertex] [--gemini-transport interactions|generate]
              [--model ID] [--voice NAME]
              [--style TEXT] [--language TAG] [--lexicon FILE] [--temperature T] [--seed N]
              [--takes N] [--parallel N] [--target-f0 HZ] [--project ID] [--location LOC]
              [--trim] [--loudnorm LUFS] [--no-stress] [--stress-cache DIR]
       tts.py --check-credentials [--backend ...]

The output is a 24 kHz mono wav; --trim or --loudnorm runs the kept take through ffmpeg into 48 kHz mono.

A Bulgarian line (--language bg, bg-BG, ...) gets its stress marks (grave U+0300) before any TTS
request: lexicon spellings, precomposed ѝ/ѐ split, acute -> grave, then a bg-stress server or the bgm-stress
plugin's local model (see bg_stress.py for the order). Answers are cached in --stress-cache (default
<outfile folder>/.stress); the words to check are printed on every run. No stress source, or a missing key, is an error
before any TTS request; --no-stress sends the line without marks.
A Bulgarian line's log line ends with its stress field: "stress: <n> marks, bg-stress|bgm-stress|cached|prepared" or
"stress: off (--no-stress)".
--prepared is for build.py: the input file is the text exactly as sent (stressed, lexicon applied), so tts.py
applies neither the lexicon spellings nor stress; --lexicon is still read for voice_f0.
With a Bulgarian --language it refuses (exit 2) a word of two or more vowels without U+0300, unless --no-stress
(build.py's opt-out) is passed too.
"""
import argparse
import base64
import concurrent.futures
import io
import json
import math
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

HERE = str(Path(__file__).resolve().parent)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import bg_stress  # noqa: E402  (stdlib only; referenced as bg_stress.X at call time, so tests can patch it)
import cost_labels  # noqa: E402  (a sibling module: it needs HERE on sys.path)

try:
    import numpy as np
except ImportError:  # the pure parts (request, parsing, picker) work without it; main() asks for it
    np = None

MODEL = "gemini-3.8-flash-tts"
FEATURE = "narrated-video"
VOICE = "Algieba"
LANGUAGE = "en-US"
# gemini-3.8-flash-tts exists only in global on Vertex; us-central1 answers 404.
LOCATION = "global"
VERTEX_URL = ("https://aiplatform.googleapis.com/v1/projects/{project}/locations/{location}"
              "/publishers/google/models/{model}:generateContent")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# The model goes in the body; Vertex has no Interactions API for TTS (400 "Unsupported model interaction").
INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
TRANSPORTS = ("interactions", "generate")
# The temperature and seed that steady pitch and tempo are not in effect there, so the run says so.
INTERACTIONS_NOTE = ("note: interactions transport sends no temperature/seed; pick takes by pitch (--takes) "
                     "or use --gemini-transport generate")
KEY_ENV = "GEMINI_API_KEY"
RATE = 24000
# The model speaks every character of the text, so the delivery goes in speech_metadata.style.
STYLE = ("Light, bright, friendly and natural speaking voice of a native {language} speaker, like a helpful "
         "colleague showing a new tool. Normal lively conversational pace, the same on short titles and long "
         "sentences. Not dramatic, not deep, not dark, not booming, no announcer voice, no suspense, no long "
         "pauses. Natural everyday pronunciation and stress.")
TEMPERATURE = 0.3
# Best effort only: the same seed gives a similar take, not the same bytes.
SEED = 1
# A short line read once can land far below or above the voice's normal pitch (82 Hz or 240 Hz against
# about 120 Hz), and neither the style text nor a lower temperature prevents it. Several takes are
# made and the one nearest the voice's usual pitch is kept; long lines vary less and get one take.
SHORT_CHARS = 45
SHORT_TAKES = 6
# Many requests at once draw 429, so one process sends at most this many together.
PARALLEL = 3
# Median F0 of the voice on long lines with STYLE; a voice not listed is compared with its own takes' median.
VOICE_F0 = {"Algieba": 120.0}
MIN_VOICED_FRAMES = 5
RETRY_STATUS = {408, 429, 500, 502, 503, 504}
TRIES = 6
TIMEOUT = 180
GOOGLE_AUTH_HINT = ("the vertex backend needs google-auth: pip install 'google-auth[requests]' "
                    "(or uv run --with numpy --with 'google-auth[requests]' ...)")
NUMPY_HINT = "numpy is needed for the pitch picker: pip install numpy (or uv run --with numpy ...)"
# Opt-in post chain for lines joined back to back: keeps 40 ms before and 80 ms after the speech, so the
# decay of the last word survives, and levels every line to the same loudness.
TRIM_FILTER = ("silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.04,areverse,"
               "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.08,areverse")
LOUDNORM_FILTER = "loudnorm=I={lufs:g}:TP=-1.5:LRA=11"
# loudnorm works at 192 kHz inside, so the output rate is set explicitly.
POST_RATE = 48000
# ffmpeg's loudnorm accepts I only in this range; checked before any request is paid for.
LOUDNORM_RANGE = (-70.0, -5.0)
FFMPEG_HINT = "--trim and --loudnorm need ffmpeg on PATH (brew install ffmpeg, apt install ffmpeg)"
STRESS_OPT_OUT = "or pass --no-stress to voice this line without stress marks"
NO_STRESS_WARNING = "warning: --no-stress: this Bulgarian line goes to the voice without automatic stress marks"
PREPARED_REFUSED = ("--prepared: a Bulgarian line without stress marks is not voiced; stress it "
                    "first (build.py does; a hand-run tts.py should drop --prepared), or pass --no-stress to voice "
                    "it without stress marks")
# A word as the --prepared guard sees it: letters with their combining marks; the vowels of Bulgarian.
MARKED_WORD = re.compile(r"[\w\u0300\u0301]+")
BG_VOWELS = set("аеиоуъюяАЕИОУЪЮЯ")


def fail(message):
    """Usage and setup errors exit 2, before any request is sent."""
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(2)


def scrub(text):
    """Removes the API key from any text that may be printed, in case an answer echoes it; call it before any cut."""
    key = os.environ.get(KEY_ENV)
    return text.replace(key, "***") if key else text


def resolve_backend(choice):
    if choice != "auto":
        return choice
    return "gemini" if os.environ.get(KEY_ENV) else "vertex"


def api_key():
    key = os.environ.get(KEY_ENV)
    if not key:
        fail(f"the gemini backend needs {KEY_ENV}")
    return key


def refreshed_credentials():
    """Vertex credentials from GOOGLE_APPLICATION_CREDENTIALS when set, else ADC; imported here so the key path needs no google-auth."""
    try:
        import google.auth
        import google.auth.transport.requests
    except ImportError:
        fail(GOOGLE_AUTH_HINT)
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds.refresh(google.auth.transport.requests.Request())
    return creds


def describe(creds, email=True):
    """The email names the project, so only --check-credentials prints it; run logs get shared."""
    sa = getattr(creds, "service_account_email", None)
    who = (sa if email else "service account") if sa else "user ADC"
    return f"{type(creds).__module__}.{type(creds).__name__} {who}"


def check_credentials(backend):
    if backend == "gemini":
        api_key()
        return "gemini api key: set"
    return describe(refreshed_credentials())


def endpoint(backend, model, project, location, token=None, transport="generate"):
    """URL and headers of one backend; with transport generate both take one body (Vertex adds cost_fields)."""
    headers = {"Content-Type": "application/json"}
    if backend == "gemini":
        headers["x-goog-api-key"] = api_key()
        return (INTERACTIONS_URL if transport == "interactions" else GEMINI_URL.format(model=model)), headers
    if not project:
        fail("the vertex backend needs --project or GOOGLE_CLOUD_PROJECT")
    headers["Authorization"] = f"Bearer {token}"
    return VERTEX_URL.format(project=project, location=location, model=model), headers


def connect(backend, model, project, location, transport="generate"):
    """Resolves credentials once per process and returns (url, headers); vertex ignores the transport."""
    if backend == "gemini":
        return endpoint(backend, model, project, location, transport=transport)
    if not project:
        fail("the vertex backend needs --project or GOOGLE_CLOUD_PROJECT")
    creds = refreshed_credentials()
    print(f"credentials: {describe(creds, email=False)}", file=sys.stderr)
    return endpoint(backend, model, project, location, creds.token)


def generation_config(voice, temperature, seed):
    """A negative temperature or seed leaves the field out, so the model picks its own."""
    voice_cfg = {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}
    cfg = {"responseModalities": ["AUDIO"], "speechConfig": voice_cfg}
    if temperature >= 0:
        cfg["temperature"] = temperature
    if seed >= 0:
        cfg["seed"] = seed
    return cfg


def request_body(text, style, generation):
    part = {"text": text, "speech_metadata": {"style": style}}
    return {"contents": [{"role": "user", "parts": [part]}], "generationConfig": generation}


def interaction_body(model, text, style, voice):
    """The Interactions form: it carries no temperature or seed, so none is sent."""
    content = {"type": "text", "text": text, "annotations": [{"type": "speech_metadata", "style": style}]}
    return {"model": model, "input": [{"type": "user_input", "content": [content]}],
            "response_format": {"type": "audio"}, "generation_config": {"speech_config": [{"voice": voice}]}}


def cost_fields(backend):
    """The body fields that tell Cloud Billing who pays; none for the Gemini API, which has no labels."""
    return {"labels": cost_labels.vertex_labels(FEATURE)} if backend == "vertex" else {}


def load_lexicon(path):
    """Returns (spoken, voice_f0); without a file there are no replacements and the default pitch table."""
    if not path:
        return {}, dict(VOICE_F0)
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        fail(f"lexicon {path}: {e}")
    if not isinstance(data, dict):
        fail(f"lexicon {path}: expected a JSON object")
    spoken = data.get("spoken", {})
    voice_f0 = data.get("voice_f0", VOICE_F0)
    if not isinstance(spoken, dict) or not isinstance(voice_f0, dict):
        fail(f"lexicon {path}: spoken and voice_f0 must be objects")
    return spoken, {k: float(v) for k, v in voice_f0.items()}


def spoken_text(text, spoken):
    """Whole-word spellings sent to TTS only, for words the model misreads; captions keep the original text."""
    for word, form in spoken.items():
        text = re.sub(rf"\b{re.escape(word)}\b", lambda _m, f=form: f, text)
    return text


# Bulgarian ѝ/ѐ (and capitals) as precomposed letters: the voice ignores their grave, so they go out as the base
# letter + U+0300. Only these four; full NFD would also split й into и + U+0306. build.py reuses this for its key.
PRECOMPOSED_GRAVES = {"\u045d": "\u0438\u0300", "\u0450": "\u0435\u0300",
                      "\u040d": "\u0418\u0300", "\u0400": "\u0415\u0300"}


def combining_graves(text):
    """Returns (text with each precomposed grave letter split into base + U+0300, {letter: count} replaced)."""
    counts = {c: text.count(c) for c in PRECOMPOSED_GRAVES if c in text}
    for c in counts:
        text = text.replace(c, PRECOMPOSED_GRAVES[c])
    return text, counts


def graves_note(counts):
    """One log fragment for what combining_graves replaced, e.g. "2 precomposed grave letter(s) (ѝ×2)"."""
    detail = ", ".join(f"{c}×{n}" for c, n in counts.items())
    return f"{sum(counts.values())} precomposed grave letter(s) ({detail}) sent as base letter + U+0300"


def sent_text(text, spoken):
    """Returns (the text TTS receives: the lexicon's spellings, then the precomposed graves split; their counts)."""
    return combining_graves(spoken_text(text, spoken))


def stress_input(text, spoken):
    """Stress steps 1-3: lexicon spellings, precomposed graves split, ACUTE -> GRAVE; returns (text_in, counts)."""
    split, counts = sent_text(text, spoken)
    return bg_stress.acute_to_grave(split), counts


def prepared_text(text, spoken, language, stresser):
    """Returns (the text TTS receives, the precomposed grave counts).

    Bulgarian with a stresser: stress_input, then the stress source when the text has a Cyrillic letter, then the split
    again as a guard (the server writes combining U+0300). Else exactly sent_text."""
    if stresser is None or not bg_stress.is_bulgarian(language):
        return sent_text(text, spoken)
    text_in, counts = stress_input(text, spoken)
    stressed = stresser.stress(text_in) if bg_stress.has_cyrillic(text_in) else text_in
    return combining_graves(stressed)[0], counts


def unmarked_bg_word(text):
    """True when a word has two or more Bulgarian vowels and no U+0300: the --prepared guard."""
    return any("\u0300" not in w and sum(c in BG_VOWELS for c in w) >= 2 for w in MARKED_WORD.findall(text))


def check_line(c):
    """One word to check, e.g. "check: пара (homograph, conf 0.52)"."""
    conf = c.get("conf")
    conf = f"{conf:.2f}" if isinstance(conf, (int, float)) else conf
    return f"check: {c.get('word')} ({c.get('source')}, conf {conf})"


def first_text(parts):
    return " ".join(p["text"] for p in parts if isinstance(p.get("text"), str)).strip()


def answer_parts(answer):
    candidates = answer.get("candidates") or []
    if not candidates:
        reason = (answer.get("promptFeedback") or {}).get("blockReason", "none")
        raise ValueError(f"no candidates in the answer, blockReason={reason}")
    return candidates[0], (candidates[0].get("content") or {}).get("parts") or []


def parse_audio(answer):
    """Returns (bytes, mime) of the first inline audio part; an answer without audio says why."""
    candidate, parts = answer_parts(answer)
    for p in parts:
        inline = p.get("inlineData") or p.get("inline_data") or {}
        if inline.get("data"):
            return base64.b64decode(inline["data"]), str(inline.get("mimeType") or inline.get("mime_type") or "")
    raise ValueError(f"no audio in the answer, finishReason={candidate.get('finishReason', 'none')}, "
                     f"text={scrub(first_text(parts))[:200]!r}")


def parse_interaction_audio(answer):
    """Returns (bytes, mime) of the first audio item in steps[].content[]; the answer is steps[0].content[0]."""
    steps = answer.get("steps") or []
    for step in steps:
        for item in step.get("content") or []:
            if isinstance(item, dict) and item.get("data"):
                return base64.b64decode(item["data"]), str(item.get("mime_type") or item.get("mimeType") or "")
    items = [i for s in steps for i in s.get("content") or [] if isinstance(i, dict)]
    texts = [i["text"] for i in items if isinstance(i.get("text"), str)]
    raise ValueError(f"no audio in the answer, status={answer.get('status', 'none')}, steps={len(steps)}, "
                     f"text={scrub(' '.join(texts).strip())[:200]!r}")


def parse_text(answer):
    _, parts = answer_parts(answer)
    text = first_text(parts)
    if not text:
        raise ValueError("no text in the answer")
    return text


def call(url, headers, body, timeout=TIMEOUT):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def send(url, headers, body, parse, timeout=TIMEOUT):
    """POSTs with retry on throttling, server errors, timeouts and answers parse rejects."""
    for i in range(TRIES):
        try:
            return parse(call(url, headers, body, timeout))
        except urllib.error.HTTPError as e:
            err = f"HTTP {e.code}: {scrub(e.read().decode(errors='replace'))[:200]}"
            if e.code not in RETRY_STATUS:
                raise SystemExit(err) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, KeyError, IndexError, TypeError,
                ValueError) as e:
            err = f"{type(e).__name__}: {scrub(str(e))[:300]}"
        if i == TRIES - 1:
            raise SystemExit(err)
        wait = 3 * 2 ** i + random.random()
        print(f"retry {i + 1} after {wait:.0f}s: {err}", file=sys.stderr)
        time.sleep(wait)


def resample(data, src_args):
    return subprocess.run(["ffmpeg", "-v", "error", *src_args, "-i", "pipe:0", "-f", "s16le", "-ar", str(RATE),
                           "-ac", "1", "pipe:1"], input=data, capture_output=True, check=True).stdout


def to_pcm(data, mime):
    """Returns 24 kHz mono 16-bit samples from raw L16 (rate in the mime type) or from a wav."""
    if "wav" in mime:
        with wave.open(io.BytesIO(data)) as w:
            if (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (RATE, 1, 2):
                return w.readframes(w.getnframes())
        return resample(data, [])
    rate = re.search(r"rate=(\d+)", mime)
    if rate and int(rate.group(1)) != RATE:
        return resample(data, ["-f", "s16le", "-ar", rate.group(1), "-ac", "1"])
    return data


def write_wav(path, pcm, rate=RATE):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return len(pcm) / 2 / rate


def post_chain(trim, lufs):
    """The ffmpeg -af chain of --trim and --loudnorm, in that order; empty when both are off."""
    return ",".join(([TRIM_FILTER] if trim else []) + ([LOUDNORM_FILTER.format(lufs=lufs)] if lufs else []))


def post_label(trim, lufs):
    """The post= log field: trim,loudnorm-16, or - when the take is written as it came."""
    return ",".join((["trim"] if trim else []) + ([f"loudnorm{lufs:g}"] if lufs else [])) or "-"


def post_process(pcm, chain):
    """Runs the kept 24 kHz take through the chain; returns 48 kHz mono 16-bit samples."""
    return subprocess.run(["ffmpeg", "-v", "error", "-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "pipe:0",
                           "-af", chain, "-f", "s16le", "-ar", str(POST_RATE), "-ac", "1", "pipe:1"],
                          input=pcm, capture_output=True, check=True).stdout


def voiced_f0(pcm):
    """Autocorrelation pitch of every voiced 40 ms frame (70-300 Hz)."""
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float64) / 32768
    size, lo, hi = int(RATE * 0.04), int(RATE / 300), int(RATE / 70)
    out = []
    for i in range(0, len(x) - size, size // 2):
        s = x[i:i + size]
        if np.sqrt(np.mean(s ** 2)) < 0.02:
            continue
        ac = np.correlate(s - s.mean(), s - s.mean(), "full")[size - 1:]
        k = lo + int(np.argmax(ac[lo:hi]))
        if ac[0] > 0 and ac[k] / ac[0] > 0.45:
            out.append(RATE / k)
    return np.array(out)


def take_f0(pcm):
    """Median pitch of a take, or None when too few frames are voiced to trust it."""
    f0 = voiced_f0(pcm)
    return float(np.median(f0)) if len(f0) >= MIN_VOICED_FRAMES else None


def semitones(f0, ref):
    return 12 * math.log2(f0 / ref)


def pick_take(f0s, target):
    """Index of the take nearest the target in semitones, so an octave up and an octave down weigh the same."""
    known = [f for f in f0s if f]
    if not known:
        return 0
    ref = target or statistics.median(known)
    return min(range(len(f0s)), key=lambda i: abs(semitones(f0s[i], ref)) if f0s[i] else float("inf"))


def take_count(text, takes):
    return max(1, takes or (SHORT_TAKES if len(text) <= SHORT_CHARS else 1))


def make_body(a, transport, text, seed):
    if transport == "interactions":
        return interaction_body(a.model, text, a.style, a.voice)
    return request_body(text, a.style, generation_config(a.voice, a.temperature, seed))


def synth_takes(synth, a, text, spoken, transport="generate", said=None):
    """Makes the takes in parallel with fixed seeds seed, seed+1, ..., so a rerun asks for the same set.

    The Interactions form sends no seed, so its takes are labelled take 1, take 2, ... instead.
    Takes are counted on text after the grave split, before stress, so both forms of a line get the same count
    (build.py too). said given: sent as is, no lexicon and no split, and the caller prints the grave note."""
    n = take_count(combining_graves(text)[0], a.takes)
    seeds = [a.seed + i if a.seed >= 0 else -1 for i in range(n)]
    labels = [f"take {i + 1}" for i in range(n)] if transport == "interactions" else [f"seed {s}" for s in seeds]
    if said is None:
        said, graves = sent_text(text, spoken)
        if graves:
            print(f"note: {graves_note(graves)}", file=sys.stderr)
    bodies = [make_body(a, transport, said, s) for s in seeds]
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(n, a.parallel))) as pool:
        return labels, list(pool.map(synth, bodies))


def best_take(synth, a, text, spoken, voice_f0, transport="generate", said=None):
    labels, pcms = synth_takes(synth, a, text, spoken, transport, said)
    if len(pcms) == 1:
        return pcms[0], ""
    f0s = [take_f0(p) for p in pcms]
    i = pick_take(f0s, a.target_f0 or voice_f0.get(a.voice))
    takes = ", ".join(f"{s}: {f:.0f} Hz" if f else f"{s}: unvoiced" for s, f in zip(labels, f0s, strict=True))
    return pcms[i], f" takes [{takes}] kept {labels[i]}"


def log_line(out, backend, a, location, takes, duration, chars, elapsed, transport="generate", stress=None):
    """Temperature and seed show what was sent: - when the Interactions body carries none. stress (stress_label),
    a Bulgarian line only, is appended last."""
    sent = transport != "interactions"
    temperature, seed = (a.temperature, a.seed) if sent else ("-", "-")
    return (f"{out}: backend={backend} model={a.model} location={location if backend == 'vertex' else '-'} "
            f"voice={a.voice} style={a.style[:30]}… temperature={temperature} seed={seed}{takes} "
            f"post={post_label(a.trim, a.loudnorm)} {duration:.2f}s audio, {chars} chars, "
            f"{duration / chars:.3f}s/char, generated in {elapsed:.1f}s" + (f", stress: {stress}" if stress else ""))


def stress_label(said, how):
    """The log line's stress field, e.g. "12 marks, cached": the U+0300 marks in the text as sent, and how."""
    n = said.count("\u0300")
    return f"{n} mark{'' if n == 1 else 's'}, {how}"


def add_backend_args(p):
    """Flags tts.py and transcribe.py share."""
    p.add_argument("--backend", choices=["auto", "gemini", "vertex"], default="auto",
                   help=f"auto: gemini when {KEY_ENV} is set, else vertex")
    p.add_argument("--project", default=os.environ.get("GOOGLE_CLOUD_PROJECT"), help="vertex project")
    p.add_argument("--location", default=LOCATION, help="vertex location")
    p.add_argument("--voice", default=VOICE)
    p.add_argument("--language", default=LANGUAGE, help="language tag, e.g. en-US")
    p.add_argument("--lexicon", help='JSON {"spoken": {word: spoken form}, "voice_f0": {voice: Hz}}')
    p.add_argument("--target-f0", type=float, default=0, help="reference pitch; 0: voice_f0[voice]")


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Gemini TTS of one text file into a 24 kHz mono wav "
                                            "(48 kHz with --trim or --loudnorm).")
    p.add_argument("infile", nargs="?")
    p.add_argument("outfile", nargs="?")
    add_backend_args(p)
    p.add_argument("--model", default=MODEL)
    p.add_argument("--gemini-transport", choices=TRANSPORTS, default="interactions",
                   help="gemini backend only: interactions (/v1beta/interactions) or generate (:generateContent); "
                        "vertex always uses generateContent")
    p.add_argument("--style", help="delivery, sent in speech_metadata; default: STYLE with --language")
    p.add_argument("--temperature", type=float, default=TEMPERATURE)
    p.add_argument("--seed", type=int, default=SEED)
    p.add_argument("--takes", type=int, default=0, help=f"0: {SHORT_TAKES} for lines up to {SHORT_CHARS} chars, else 1")
    p.add_argument("--parallel", type=int, default=PARALLEL, help="takes requested at the same time")
    p.add_argument("--trim", action="store_true",
                   help="cut the silence at both ends, keeping 0.04 s before and 0.08 s after the speech")
    p.add_argument("--loudnorm", type=float, default=0, metavar="LUFS",
                   help="normalise the kept take to LUFS, e.g. -16; 0: off")
    p.add_argument("--check-credentials", action="store_true", help="print the credential kind, then exit")
    p.add_argument("--no-stress", action="store_true",
                   help="send a Bulgarian line without automatic stress marks (homographs will be misread)")
    p.add_argument("--stress-cache", metavar="DIR", help="cache of the stress answers; default <outfile folder>/.stress")
    p.add_argument("--prepared", action="store_true", help=argparse.SUPPRESS)
    a = p.parse_args(argv)
    if not (a.check_credentials or (a.infile and a.outfile)):
        p.error("infile and outfile are required")
    lo, hi = LOUDNORM_RANGE
    if not (a.loudnorm == 0 or lo <= a.loudnorm <= hi):  # NaN fails both
        p.error(f"--loudnorm {a.loudnorm:g}: use 0 (off) or a target from {lo:g} to {hi:g} LUFS, e.g. -16")
    if a.style is None:
        a.style = STYLE.format(language=a.language)
    return a


def line_said(a, text, spoken):
    """Returns (the text as sent, the precomposed grave counts, the log line's stress field or None) for main;
    prints the stress warnings and checks."""
    bulgarian = bg_stress.is_bulgarian(a.language)
    if a.prepared:
        said, graves = combining_graves(text)
        if bulgarian and a.no_stress:          # build.py's opt-out ("stress": false, --no-stress): loud, voiced
            print(NO_STRESS_WARNING, file=sys.stderr)
            return said, graves, "off (--no-stress)"
        if bulgarian and unmarked_bg_word(said):
            fail(PREPARED_REFUSED)
        return said, graves, stress_label(said, "prepared") if bulgarian else None
    if not bulgarian:
        return (*sent_text(text, spoken), None)
    if a.no_stress:
        print(NO_STRESS_WARNING, file=sys.stderr)
        return (*sent_text(text, spoken), "off (--no-stress)")
    cache = Path(a.stress_cache) if a.stress_cache else Path(a.outfile).parent / ".stress"
    try:
        stresser = bg_stress.Stresser(cache)
        said, graves = prepared_text(text, spoken, a.language, stresser)
        checks = stresser.checks(stress_input(text, spoken)[0])
    except bg_stress.StressError as e:
        fail(f"{e}; {STRESS_OPT_OUT}")
    for c in checks:
        print(check_line(c), file=sys.stderr)
    how = stresser.source_name if stresser.calls else "cached" if stresser.hits else "no Cyrillic"
    return said, graves, stress_label(said, how)


def main(argv=None):
    a = parse_args(argv)
    backend = resolve_backend(a.backend)
    if a.check_credentials:
        print(check_credentials(backend))
        return
    text = Path(a.infile).read_text(encoding="utf-8").strip()
    if not text:
        fail(f"{a.infile} has no text")
    if np is None:
        fail(NUMPY_HINT)
    chain = post_chain(a.trim, a.loudnorm)
    if chain and not shutil.which("ffmpeg"):
        fail(FFMPEG_HINT)
    spoken, voice_f0 = load_lexicon(a.lexicon)
    said, graves, stress = line_said(a, text, spoken)  # before connect(): a stress error costs no TTS request
    t = time.time()
    transport = a.gemini_transport if backend == "gemini" else "generate"
    parse = parse_interaction_audio if transport == "interactions" else parse_audio
    if transport == "interactions" and (a.temperature >= 0 or a.seed >= 0):
        print(INTERACTIONS_NOTE, file=sys.stderr)
    url, headers = connect(backend, a.model, a.project, a.location, transport)
    if graves:
        print(f"note: {graves_note(graves)}", file=sys.stderr)
    cost = cost_fields(backend)
    pcm, takes = best_take(lambda body: to_pcm(*send(url, headers, {**body, **cost}, parse)), a, text, spoken,
                           voice_f0, transport, said)
    # The picker has measured the raw takes; the chain runs once, on the kept one.
    d = write_wav(a.outfile, post_process(pcm, chain), POST_RATE) if chain else write_wav(a.outfile, pcm)
    print(log_line(a.outfile, backend, a, a.location, takes, d, len(text), time.time() - t, transport,
                   stress))


if __name__ == "__main__":
    main()
