---
paths:
  # The TODO file of the repository, its parts and its archives.
  - "docs/plans/TODO*.md"
  - "docs/plans/done/*todo-archive*.md"
---

# The TODO file holds only the open items (2026-12-23)

<!-- Fill in the path of the repository's TODO file if it is not docs/plans/TODO.md. -->
This holds for the repository's TODO file (`docs/plans/TODO.md`), for everyone who writes it with Claude Code, also
without the owner's personal settings.

## The rule

- TODO keeps **only the open items**, each one whole: the decisions, how far it got, what is left, who decides.
- A closed item (done, accepted, refused) does not stay struck through in TODO. It moves to an archive file in
  `docs/plans/done/` (`YYYY-MM-DD-todo-archive-<N>-<topic>.md`), several items per file, grouped by topic or period.
  The entries move unchanged; only relative links are fixed. The top of the archive file says where and when the
  entries came from, and the outcome of each item.
- Below the open items TODO has an `## Archive` section (named in the TODO's own language): a link to each archive
  file and the list of IDs in it, so an old reference such as "TODO.md KS1" in another document still leads to the
  item.
- An item's ID never changes and is never used again.

## When

When TODO fills up with closed items, or at the end of a stage (a release, a one-by-one pass). An open item does not
go to the archive until its owner closes it.

## Before the commit

- No ID is lost: every ID of the old TODO is in the new TODO or in an archive.
- No relative link in TODO or in the archives is broken.

## Why

A TODO where the open items sit among hundreds of closed ones is not read: in one repository TODO reached 691 lines
while one item was open. After the split it was 27 lines, and the history stayed in `docs/plans/done/`.
