# Editing: what the picture shows and when

What one owner asked for, round after round, while one long narrated film of a web game
was made (about 6.5 minutes, about 50 segments, 13 versions, 2026-10). The same few rules came back
in most comments; each cost at least one re-record when it was learned late. Read this before the
first recording and check every segment against it before review.

The numbers are for a narrated film of several minutes for adults who decide about a product. A
60–90 s store trailer cuts faster.

## Every word on screen is spoken

The owner's strongest rule: "it annoys me when the narrator does not say what is written on the
screen; the narrator may say more, but the screen must not say one thing the narrator never mentions".

- A slide shows only what the narrator says, and each item appears on its word. Before review,
  list every title, card, label, list item and number of each slide against the narration words;
  fix each mismatch from one side or the other.
- A product slide holds 3–5 short items and shows the kind of thing, not one worked example with its numbers and sub-labels.
- Never use a background image with baked-in text you cannot edit: rebuild it as a slide.
- An end card's URL or brand name is spoken, from an explicit `tts` form in the narration language.
- The narrator never names another character than the one on screen. When the product limits which
  character can appear, change the line or the shot, and ask the owner.
- Captions of the product's own lines and explanatory notes ("Listen — the game says it") are a
  presentation style. In a narrated trailer for adults the owner removed them all: the picture and
  the voices carry the meaning. Ask which style at the start (see [story.md](story.md#structure)).

## The narration drives the cut

- The shot that illustrates a phrase is on screen when the phrase starts: "what is said is what is
  seen". Cut in the pause before the phrase, about 0.1–0.2 s before the first word, never inside a
  word. A cut 0.12 s before the end of a word was a review finding.
- Take word onsets from the sentence times in `<stem>.timeline.json` or from the energy of the
  narration stem (`<stem>.voice.wav`, or a piece's `voice.wav` in
  `<stem>_pieces/<id>/<mode>/<gen>/`), not from a transcriber: after silence one put a word 0.28 s
  early and stretched the first word to 0.00. Use transcriber word times as a rough guide inside a
  sentence only.
- When a sentence makes two or three claims, show each on its clause. If no take shows the
  evidence, record a short take for it instead of stretching a general shot.
- Let a sentence run over the next picture (an L-cut) when the action continues.
- No narrator pause longer than about 1 s inside a segment: it reads as dead air. Gain screen time
  with more meaningful words: each item a montage shows gets a clause that says what the user does
  there. One rewrite took the longest silence from 2.4 s to
  0.9 s with the same shots and the same length.

## Product footage in film mode

A marketing film is not a screen recording. Hide the product's chrome and keep what carries the
task:

- **Hide:** navigation, maps, counters, toasts, speech bubbles that repeat the audio, speaking
  indicators, settings and system controls (language, accessibility "hear again", favourites, help,
  sound, pause/back), date and level labels, mission-complete cards, reward pop-ups, tutorial
  cards, transient widgets.
- **Keep:** the question, the choices the user makes, the feedback, and the UI that carries a game's
  meaning (score, timer, lives, the board). In this film the screens with a task kept their own tools while
  the overview screens lost all of their HUD.
- Do it at record time with an injected stylesheet, never by changing the product (see
  [sources.md](sources.md#film-mode)).
- Decide keep or hide per element once, early: show the owner one frame of every screen with each
  overlay labelled before the recording round. The policy changed three times in this film, and
  each change was a re-record of 9–17 scenes.
- Do not stamp your own brand badges or section labels on gameplay either; the structure belongs to
  the narration and the music.
- Check the first and the last second of every cut frame by frame: a 22-frame card flash slipped
  past a contact sheet of one frame per 0.5 s.

## Show the learning and its payoff

- Every task clip shows the task, the user's correct action and the product's feedback, large
  enough to read on a phone. The question stays readable for at least 3 s.
- The product's feedback ("Right!") sounds after the narrator, never under it.
- The success state (the green answer, the praise, the reward) stays on screen for at least 2 s and
  ends inside the clip. A cut tool should refuse a take whose feedback is missing or cut off rather
  than leave it to a viewer. When the segment's `maxSecs` leaves no room for that, ask the owner;
  do not trim the payoff silently (one payoff was left on screen for 1.1 s).
- The footage contains what the narration claims. A feature named over a product that does not
  have it is the first thing an owner sees. Grep the product's content when needed.
- Write one line per shot, "this frame shows X", and check the frames at its start, middle and end
  against it. A state that reads as failure (a grey-out, a red box) never carries a positive line.

## Camera and cutting

A checklist the owner approved for every gameplay shot:

- Shot lengths: wide 4–7 s, action 2.5–4 s, explanation 6–10 s, nothing under 1.5 s.
- One eased move per shot (smoothstep), slow: a pan of at most about 8°/s, a push-in of at most 1.5×
  over 4–6 s.
- Wide → medium → close. A hard cut by default.
- Keep the 180° line and change the angle by at least 30° per cut. Leave lead room, keep the horizon
  level, nothing between the camera and the hero.
- With a camera the product locks (a chase cam, a fixed board), vary the moment and the content of
  the shot, not the angle. Two shots of near-identical framing get a short dissolve (0.4 s here),
  which reads as a time jump; different places get a hard cut.
- An emotional beat (fear, relief) gets an eye-level close-up of the face, on the
  same side of the 180° line; let the dialogue run across the cut. Check the expression in an
  extracted frame, and start a turn towards the camera at least 0.5 s before the cut, or the shot
  opens on the back of the head.
- Show the stakes in the frame: when a scene shows the wrong way, the frame shows why it is wrong.
  Stage what the product's defaults remove.
- The staging is believable: the character is within reach of what the narrator says the character reads,
  facing it, not behind glass.
- A companion that loops stop-and-go reads as a bug: script a slow idle wander off the camera axis.
- **Gaze in a dialogue shot is balanced**: each character looks mostly at whoever speaks or acts, a
  third character at whoever matters at that moment, and the target changes with the action. A
  head that drifts away for long (down, up, at the floor, at a pet, at the camera)
  is a defect: one owner flagged five in one pass (a head bowed, a head bobbing towards each speaker, one looking up,
  one staring at the ground, two faces hidden from the camera). The opposite is a defect too: after a fix that locked every
  head on one person each frame, the same owner asked for balance instead of a stare, and the lock had
  also killed a character's cheer at the end of its scene. Turns are eased,
  short natural glances away stay, and the product's own idle and celebration animations play. Write
  a gaze plan next to the shot list, per line: who looks at whom, and when it changes. How to do it
  in a recording: [sources.md](sources.md#gaze-in-a-dialogue-take).
- Two characters facing each other along the camera axis hide both faces: put the camera side-on at
  face height, three-quarter on the main character. A scene built for one view can show an empty
  backdrop from the side; frame tighter or stage a backdrop for the film. A small, distant hero who
  turns to a partner shows less face: choose the camera together with the gaze.
- Record at full detail: level of detail, culling and impostors off (see
  [sources.md](sources.md#full-detail)).

## Short stories, one idea per segment

- Tell a story in the beats that prove the point: start late, leave early, show the teaching moment
  longest, cut waiting, repeated dialogue and the full procedure. One story went from 96 s to 45 s
  and was approved.
- A segment shows one activity. When the owner says "a bit longer", lengthen the demonstration (one
  more correct action and its payoff), not the setup.
- An animation that builds to a point (a line reaching its end, a counter, a chart) completes and
  holds 0.7–1 s before the cut. The segment follows the animation; its cap is the owner's to raise.
- A segment that cannot be shot from the current product under these rules, or that repeats a point
  made later, is dropped, not patched. Then check the lines that refer to it and the music anchors.

## When the voice outlasts the clean picture

- In this order: re-cut, use another take, or hold a chosen frame before the unwanted element (a
  card, a claim the film no longer makes). The build already holds a clip's last frame when the clip
  is short.
- Slowing the picture evenly (frame blending) filled one segment but made blended frames a reviewer
  flagged. Use it only with the owner's OK and say so in the segment's notes.

## Overlays synced to a recording

An HTML scene beside or over a recording (a split screen where a character animation shows the other
side of a two-player moment) takes its sync points from the recording's own event log at render
time, never from constants. One recut moved the clip 1.42 s and the hard-coded half ran ahead of the
real one. The same holds for slide reveals: time them from the narration plan (the sentence times in
`.timeline.json`), so a new take re-times the slide; check the cue times after every new take.
