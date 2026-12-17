# Review rounds of a long film

How to run the rounds of a long narrated film with an owner and several helpers: what the owner
sees and when, how comments become work, who reviews what, and how a version is published. Drawn
from one film of about 50 segments that went through 13 versions in about 10 coordinating sessions
(2026-10). Where a number was measured it says so; the rest is that project's experience, not a
benchmark. The build side (one piece per segment, the take cache, the lint) is in
[build-and-storage.md](build-and-storage.md); the comment page is the `video-review` skill.

## Where the time of a round goes

A round that changed 5 segments took 40.5 minutes (measured). The media work (takes, pieces, the
join) was about 8 of them, and the full-size encode of the 8-minute film 36 s. The rest went to
helpers starting, reading and writing reports and patches, an integrator, and six code reviews in a
row. So:

- **Size the helpers to the round.** Text, voice and picture tweaks: one or two helpers, the
  comments grouped by segment, each editing the segment files directly and building only its ids.
  Parallel writers only for new recordings or code. A later round of 4 fixes done that way took about
  50 minutes, publish included.
- **Half-size drafts do not pay.** They saved under a minute per round and the owner could not judge
  slide text or line wraps on them; keep the final size for anything the owner looks at.
- **Media is reviewed by the owner and a lint, code by a reviewer.** The owner sees the media output
  first; their "ok" accepts a media-only change. A code or data change gets its review in parallel,
  and that review blocks only the push, never their viewing. In one round six code reviews found one
  real media defect; a code reviewer cannot judge a take or a slide. The lint
  (`film_lint.py`, plus your own checks: no narrator over app speech, every length under its cap,
  every music anchor inside its segment) runs on every helper's output.
- **Product questions wait; technical defaults do not.** Take the recommendation on a technical
  point, mark it reversible and show the result: a round waited 27 minutes for answers a preview
  would have given. A preview whose inputs did not change is the version; do not join it again.
- **Upgrade tools between rounds**, not inside one (see build-and-storage.md).

## The owner's pass

- **Wait for the whole pass.** "Write down every recommendation, but wait until I have put my
  comments in; where several are on the same parts, redo those once." The round starts when the
  owner says the pass is done.
- **Group the comments per segment**: one rework and one new take per segment. With one take per
  segment, two comments on one segment done apart cost two takes.
- **Ask about an ambiguous word before any work starts**, with the readings and a recommendation.
  "Remove the generated one" was read as the new voice when the owner meant the generated picture,
  and the segment went back and forth over three rounds; "make it bigger" was read as longer. A vote
  among helpers never settles what the owner meant.
- **Read the quoted words, not only the anchor.** A comment can sit on the wrong segment; search
  the quote in every input first (the `video-review` skill, step 1).
- **Keep the owner's rulings verbatim** in one file that every round's hand-over carries forward,
  and each round as data: the ask, the change per segment with its lengths before and after, the
  commands, the checks run.
- **A proposal against an earlier ruling** is allowed only next to that ruling, with the one-line
  way back.

## The review unit is the segment

- After the first full cut, the owner reviews per segment: one piece, its takes, its stems. The owner
  watched a 491 s film to judge 5 changed parts (about 50 s). `build.py parts` writes the listing
  that lets `video-review` play the current pieces of every segment as one film, with the changed
  ones marked, without joining a new version.
- **Join and publish the whole film every two or three rounds**, or when a length or the music
  changed: music seams and the flow across segments are judged only in the joined film.
- **With every changed segment** give the owner a before/after contact sheet with the narration words
  under the frames and the frames around each cut, and a short voice-only A/B file of the changed
  windows (no music under it, so the voice is judged). With every version, a sheet of only the
  changed segments and a note "segment → what changed → which comment".
- **The owner's ear is the only check for stress and prosody.** Store their verdict per take; when a
  text change replaces a take they accepted by ear, say "needs your ear again" in the hand-over.

## Reviewing a film change

- **Look at frames, not only at diffs.** Every blocking defect of one day was visible only in frames
  or in the voice stem's silence map: an overlay half running 1.42 s ahead of the recording, a shot
  whose frame showed an error state under a positive line, a cut 0.12 s before the end of a word, a
  payoff held 1.1 s. Extract frames at the start, at every cut, at the payoff and at the end of each
  changed segment, and read them next to the segment's one-line intent ("this frame shows X").
- **The reviewer gets the owner's latest rulings** for the segment, and starts only after the writer
  reports done: one review flagged a line the owner had just removed, read against the old ruling.
- **Say what was checked by machine and what by ear.** Every publish report of that film ended with
  "the film was not watched or heard end to end; the checks were two frame sheets and the numbers".
  Write that plainly and point the owner at the changed parts first.
- **A media defect a reviewer finds once becomes a check** that refuses it in the tool that made it
  (a missing payoff, a cut-off take, a stale music file, a missing file in a render).

## Publishing a version

On the review page (see the `video-review` skill): check the new manifest first, archive the shown
version, copy the new video to a temporary name and move it over the live file, write the manifest,
record the version. Comments the owner adds meanwhile go through the tool's lock; compare the comment
count before and after. `review.py archive --note` writes the note on the version being archived.

For a public page:

- Plan the hosting from the size at the start: 1080p at crf 18 ran about 28 MiB per minute, so a
  6.5-minute film was 174–188 MiB, far over a 25 MiB static-asset limit. Serve it from object storage
  with byte ranges, and check two range requests (the start and a deep offset) for 206 with the right
  total size.
- Remux with `-c copy -movflags +faststart` so playback starts before the download ends; a poster
  frame (one at 4 s, 1280 wide, worked); the newest version first and the older ones linked;
  `?v=N` on the video and the poster against caches; `noindex`; the length from the measured file.
- Check the storage account before every upload, retry an upload that fails on the connection, and
  use ASCII file names: a non-ASCII object key answered 404 unless uploaded under its encoded form.
- The page and its poster live in git: a deploy that copies the working tree dropped a page kept only
  in an ignored folder. Deploy only from a branch that has the serving code.
- Write the steps as one script with a dry run and a stop at the first failure: by hand they took
  8–15 minutes per version and each version repeated the same traps.

## Shell and helper scripts

- In zsh write every variable braced and quoted, `"${VAR}"`, above all before a `:`: `$SHA:r` applied
  the `:r` modifier and broke a push.
- Resolve a helper script's default paths from the repository root, not the current folder, and
  print its defaults from the argument parser, so the help cannot drift from the code.
- Run the host app's own test suite only when the round changed the app, not on every film round.
