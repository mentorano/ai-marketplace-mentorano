# Audio mix: voice, source sound and music

Everything here was learned making about a dozen narrated pitch, presentation and trailer videos
of a web app whose recordings carry the app's own sound. Unless a line says
otherwise, the numbers were measured at 1920×1080 30 fps, voice at −16 LUFS, ffmpeg filters as
named, in 2026-10. They are a starting point for another source, not a law.

The script is `shared/scripts/mix.py` (a module and a CLI):

```
mix.py measure <src> --from S --dur D [--pad 3]     → {"lufs", "lra_high", "used"}
mix.py gain-expr [--lufs L] --duck 22 --open 3 --pre P --dur D --windows '[[a,b],[a,b,true],…]' [--ramp 0.3]
mix.py music <video.mp4> <timeline.json> <music> <out.mp4> [--under -14] [--open -3] [--from 0] [--fade-in 1] [--fade-out 2] [--ramp 0.35]
mix.py loudnorm <in> <out.wav> [--lufs -16]          → 48 kHz stereo wav
mix.py loudness <file>                              → {"I", "LRA", "TP"}
```

`gain-expr --windows` takes the voice items of one piece relative to the voice start; a third
element `true` marks a pause. `--lufs` left out means "no level measured" (gain 1).

## Sentences (voice)

- Every sentence is trimmed at both ends: `silenceremove` at −45 dB keeping 0.04 s before and
  0.08 s after the speech, so the decay of the last word survives.
- Then `loudnorm=I=-16:TP=-1.5:LRA=11` per sentence and 48 kHz mono. All the ducking numbers below
  are relative to this −16 LUFS voice.
- At the join of two sentences: a 12 ms fade in and a 30 ms fade out on each, else they click.
  Gaps are `apad`, pauses are `anullsrc`.

## Measuring the source

One fixed duck for every piece (0.3 = −10 dB) left the source 10–14 dB under the voice in some
pieces and on top of it in others: recordings differ in level. So each piece is measured:

- `ebur128` over the piece plus 3 s on each side (clamped at 0). Without the padding, a short
  piece with one loud effect was measured by that effect alone, and the rest fell under −60 dB.
- The level is `LRA high` (the 95th percentile of the 3 s loudness), else the integrated `I`,
  else none (gain 1). Silence reads `I: −70` with `LRA high: 0.0`, and under 3 s of audio
  `LRA low`/`LRA high` both read 0.0. Neither is a level, so `mix.py` drops both.
- Gains: `lo = 10^((−16 − duck − level)/20)` while the narrator talks, `hi` the same with `open`
  in pauses; never above +15 dB, so a quiet stretch is not blown up.
- Defaults: `duck` 22 dB, `open` 3 dB under the voice. Target: the median sentence ≥ 20 dB over
  the source, the worst ≥ `duck − 5` (17 dB).
- A shallower duck is an owner's taste, not an error. One owner wanted "the same game background
  under the narrator as in the shot before and after"; that film's own tool let the background
  drop only about 6 dB while the narrator talked. Here that means a small `duck` on the storyboard
  or the segment (for example `"duck": 9`: the source 9 dB under the voice instead of 22). `check.py` then reports the source as too loud under the voice, so say so in
  the report. The app's speech is never ducked under the narrator: the narrator waits for it.

## Ducking: an expression, never `sidechaincompress`

`sidechaincompress` cut 0.2–0.5 s off the sound of every piece. That left holes at the joins,
and the sound ran up to 2.4 s ahead of the picture by the end. The duck is a per-frame gain built
from the known sentence times instead:

```
volume='lo+(hi-lo)*pow(w,2)*(3-2*w)':eval=frame
w = max_i clip(min((t-a_i)/0.3, (b_i-t)/0.3), 0, 1)
```

- Windows `[a_i, b_i]`, where the source is up: every narrator pause, a voice-free start of ≥ 1 s
  (before the first sentence), a voice-free end of ≥ 1 s. No sentence at all → the whole piece at
  `hi`.
- The 0.3 s smoothstep ramp sits inside the window, so the voice never starts over a loud source.
- The short breaths between the sentences of one segment stay ducked. Opening the source there
  makes it pump.
- A recording with no audio stream gets `anullsrc` first, else `[0:a]` does not exist.

## Joins

Audio fades of 0.3 + 0.3 s at every join made a 0.2–0.3 s hole under the ducked source. Use
0.1 s at each end, and `min(0.1, D/4)` for a piece shorter than 0.4 s, so a one-frame piece gets
no negative fade start.

## Frame-exact pieces

- A piece lasts a whole number of frames: `D = ceil(seconds · fps) / fps`. So a length written
  in seconds rounds **up**: `secs` 5.667 at 30 fps is 170.01 → 171 frames. When a segment must
  be exactly N frames, write N/fps cut a little short at three decimals (170 frames: 5.666 s,
  169.98 → 170), not rounded to the nearest. `secs` is a minimum: this works only when the
  voice plus `pre` and `post` fits in N/fps.
- Cut the picture by frame count, `-frames:v N` with `N = round(D · fps)`, and the sound with
  `atrim=0:D`. A time limit rounds the wrong way: `-t 6.567` for 197 frames (6.5667 s at 30 fps)
  took a 198th frame, and the picture came out 33 ms longer than the sound. Setting `-t` just under
  the last frame (`D − 0.0005`) fixes the picture but also trims the PCM 0.5 ms per piece.
- Seek the source with `-ss` before `-i`, then `asetpts=PTS-STARTPTS,apad,atrim=0:D` on its sound.
  That is exact enough for a clip's own sound, cut on whole frames. It is not for music that must
  land on a sample: an input seek on AAC landed 160–1024 samples (3–21 ms) off, depending on the
  seek point, and moved every beat with it. `mix.py` decodes the music from its start and cuts
  `from` by sample count; do the same (or seek after `-i`) in your own tools, and cross-correlate
  two renders (±1100 samples) before you call a difference between them real.
- Make every piece's sound exactly `frames · rate / fps` samples (`atrim=end_sample=`): a builder
  that trimmed 24 samples per piece made the sound of piece k start k · 0.5 ms early, 27 ms by the
  54th piece.
- Check each piece with ffprobe: sound and picture more than 0.05 s apart → stop.

## PCM pieces, one AAC encode

AAC adds about 25 ms of priming at every join. Over 2:20 of pieces joined with `concat -c copy`
that drifted 0.44 s. Pieces are `.mov` with `pcm_s16le` 48 kHz stereo audio, joined with
`-c copy`, and AAC 128k is encoded once, at the end.

## Size

A 24 MiB budget with a 2-pass H.264 encode fits a few minutes of 1920×1080 30 fps; gameplay looked
clean at 0.5–1.2 Mbit/s. A music bed mixed after the encode needed `--mb 22` to leave room for
it. Mixing the music before the single AAC encode (the storyboard's `music` block) keeps it inside
the budget's audio share, so no headroom trick is needed.

## Recordings with gaps in the sound

A recording whose audio has gaps or a late start drifts against the picture. Pass its sound
through `aresample=async=1000:first_pts=0` before the build. For a file recorded elsewhere:

```
ffmpeg -i in.mp4 -c:v copy -af aresample=async=1000:first_pts=0 -c:a aac -b:a 192k fixed.mp4
```

## Music bed

- The music file is first loudness-normalised to −16 LUFS (`mix.py loudnorm`), so `under` and
  `open` are relative to the voice.
- Envelope at 1000 samples/s from the timeline: for each sample, `d` = the distance to the nearest
  `[a − 0.15, b + 0.25]` of any voice item (pauses included: the source is up there),
  `k = min(1, d/0.35)`, gain `lo + (hi − lo)·k²(3 − 2k)` with `lo` = −14 dB and `hi` = −3 dB.
- Runs: music plays only in the segments marked `"music": true`; consecutive marked segments
  form one run, and the bed is silent outside the runs. Each run starts the track at `from`
  (looped as needed), with a fade-in of `fadeIn` (default 1 s) and a fade-out of `fadeOut`
  (default 2 s), each cut to half the run, smoothstep. A timeline without the per-segment flags
  (written by an older version) is one run over the whole video.
- Mix: the run bed times the envelope (`amultiply`), then
  `amix=inputs=2:normalize=0:duration=first,volume=-1.5dB,`
  `alimiter=limit=0.84:attack=2:release=60:level=disabled`. The limiter catches the voice and the
  open music adding up.
- Put the music's own pauses and turns on the story's turns. Cut the music to the voice draft,
  not to the picture.
- `mix.py music` works on a finished mp4 (video copied, AAC encoded a second time). Prefer the
  storyboard's `music` block, which mixes before the single AAC encode.
- A quiet bed under narration can **lower** the integrated loudness (by 0.1–0.5 LU for a
  −28 LUFS bed under a −17 LUFS piece): pauses that fell under the −10 LU relative gate now pass
  it and count. That is not a loss. To prove a mix added only the stem, subtract both inputs
  from it; the residual must be silent (astats RMS and peak at −inf, or within float rounding):
  ```
  ffmpeg -i mix.wav -i stem.wav -i orig.wav -filter_complex "[1:a]volume=-1[s];[2:a]volume=-1[o];[0:a][s][o]amix=inputs=3:normalize=0,astats" -f null -
  ```
  This holds only for a plain sum: after a gain, a limiter or a lossy encode the residual is not
  silent. Compare levels in fixed RMS windows, not by integrated LUFS.
- Record the app with its own music off and play music only where the storyboard asks for
  it: a music bed under recordings that already carry the app's music doubles it, and a cut in
  the middle of the app's track is heard at every shot change.

## Music in a long film: by scene, on its own lane

One long film (about 50 segments, 13 versions) changed its music three times on the owner's word:
one looped song from end to end ("the music should play all the time"), then cues with rests ("not
here, the music clutters it"; "less music in dB"), then music by scene ("music that suits the scene
and underlines it, on its own lane that I can turn on and off"). The last one stayed. What it took:

- **Music is a lane from the first build**, planned as data and rendered without touching the
  pieces, so a change of taste is a re-render of one lane, not a rebuild. **Today** the storyboard
  has one `music` file played in the runs of segments marked `"music": true` (see the pitch-video
  skill). Several songs, crossfades between them, rests and accents are **by hand**: the film kept
  its own cue list and renderer; the plugin has no feature for it.
- **Start with a written plan per section:** the mood, where the music stops, which song and which
  part of it. Silence is a choice for serious or informational sections. A section change gets its own cue, and the main
  theme comes back at the start, the high point and the finale: with on-screen section labels gone,
  the music carries the structure.
- **Levels that lasted** for a film at about −17.5 LUFS integrated: the music open at about
  −30 LUFS (12–13 LU under the film), ducked about 6 dB more under the narrator and 9 dB under the
  app's own speech. Start lower and let the owner raise it; v7 at −25.8 LUFS open was "too much".
- **Duck under the app's speech too**, not only under the narrator. **Today** the envelope knows
  only the narrator's items.
- **Anchor every music event to a segment and an offset** (`{seg, at}`), never to film seconds:
  dropping a 4.8 s segment then changed no number. Check every anchor after each build that changes
  a length: an accent past its segment's end, a rest whose end comes before its start after a
  reorder, and an accent put at a rounded sentence end (5.75 for a voice that ends at 5.753) that
  was merged into the duck and came out cut. Place an accent at or after the exact voice end from
  the timeline.
- **A song change at a cut is an equal-power crossfade** of about 1.5 s centred on the cut, never a
  fade to silence and a restart (that left −47…−72 dB holes at 6 of 9 song changes). Render the
  music on the whole film timeline and cut it per segment afterwards: music rendered per segment
  cannot crossfade, and the joined film then hears each crossfade once.
- **No duck "pump" at a cut.** A short pause that crossed a segment join opened the duck: the music
  rose 10–12 dB for under a second before the cut and dropped after it (12–18 dB on 11 seams). The
  fix: pauses that cross a join stay ducked up to 2.7 s when speech resumes within 1 s after the
  join; inside a segment the merge stays 1.5 s. Pump fell to 2–6 dB. **Today** the envelope opens
  every voice-free stretch of its own rule, joins included.
- **Loop a song at a matched point** (a loop point found by spectral similarity, refined by
  cross-correlation, crossfaded with the gain corrected for the measured correlation), never by a
  hard restart. **Today** a run restarts the track at its end.
- **The joined film plays exactly what the owner approved in the parts.** Use one music render for
  both, refuse a music file older than its piece or of another sample count, and prove the result
  by subtraction (above), not by loudness.
- **Every song has a recorded licence** in the music plan; an unconfirmed one blocks publishing.

## Reused audio, baked-in songs and tonal sounds

- **Audio reused from an older edit carries its own mix.** A segment that kept an earlier film's
  voice track also kept that film's music, and the new music on top made two songs ("the musics
  differ a little"); nine reused slides had their floor 1.5–5.3 dB over the new music in the
  narrator's pauses. Detect it by the floor in the narrator's pauses: about −35 dB is a bed, a
  clean piece is at −49 dB or lower. Re-voice such a segment over clean source sound, or play no
  film music over it, and run the check again when you go back to an older version's audio.
- **"Cacophony" usually comes from the app's own tonal sounds**, not from a song baked into a take.
  Prove a baked-in copy before you blame the take: correlate each segment's sound against every song
  in use (phase correlation per 4 s window). A real copy had a peak ratio of about 18 or more AND a
  best lag that grew by exactly 4.0 s per 4 s window; noise sat at ratio 8–14 with random lags. Keep
  a positive control. The clashes the owner heard were the app's own tonal signals under
  the music: rest the music there and drop its accents.
- **An app sound the story needs but that does not read** (a ring 5 dB over the ambience) gets a
  clean added effect on the app's own event, with room to the voices on both sides and well under
  the dialogue. State its level as a target against the neighbouring voice and measure it in the
  built piece: a nominal −20 dBFS meant as 8 dB under a voice measured 1.6 LU under.

## Seams and checks

- Piece edges where the app's sound steps by more than 6 dB (an app scene next to a silent slide;
  +18.5 and +13.6 dB with only the 0.1 s join fade) are worth a listen; list them for the owner.
- Pieces that peak at 0 dBFS go into the film as they are. `check.py` does not measure the true
  peak; read it with `mix.py loudness <file>` (`TP`), keep it at −1 dBTP or lower, and fix it in the
  piece mix, not only on the final film (one film's own tools warned about a 0 dBFS peak for five
  versions and nobody fixed it).
- A check knows the additions it should skip (an added ring tripped a ducking check as a "stem drop
  12.65 dB"), or a known permanent fail hides a real one.
- A check that cannot measure says `unchecked` and why; it never passes quietly. A deliberate change
  of song section is measured against the part that starts, not the one that ends.

## Numeric check thresholds

| Measure | NOT OK when |
|---|---|
| source under each sentence (RMS voice − RMS source, 8 kHz mono) | worst < `duck − 5` dB (17 at the default); median reported, target ≥ 20 |
| loudest 0.4 s of the source per sentence | reported only |
| source in each pause vs the voices' median (with a music bed: the power sum of source and music, `10·log10(10^(s/10) + 10^(m/10))`; the voice target when there is no sentence) | below median − 25 dB: move the pause onto the sound. The music is ducked to −14 dB in pauses too, so music alone rarely lifts a pause into its band |
| voice silences (`silencedetect -35 dB, d=1`) | ≥ 1 s of one outside the expected quiet stretches |
| holes in the final sound (`silencedetect -60 dB, d=0.25`) | any under a source, slide bed or music; `-50 dB ≥ 0.3 s` breaths reported only |
| sound vs picture duration | > 25 ms |
| AAC packet gaps | any > 50 ms |
| sync: cross-correlation final vs voice track, 6 s window, ±250 ms | \|lag\| > 20 ms at the start or the end |
