"""Grave stress marks in a text: split them off, and put the author's marks back onto a stressed copy.

Standard library only; used by bg_stress.py.
"""
from __future__ import annotations

import re

GRAVE = "\u0300"
LETTERS = re.compile(r"[^\W\d_]+")
MARKED_WORD = re.compile(f"(?:[^\\W\\d_]{GRAVE}?)+")


def split_marks(text: str) -> tuple[str, set[int]]:
    """(the text without GRAVE, the indices in it of the letters a GRAVE follows)."""
    plain: list[str] = []
    marks: set[int] = set()
    for c in text:
        if c != GRAVE:
            plain.append(c)
        elif plain:
            marks.add(len(plain) - 1)
    return "".join(plain), marks


def keep_given(text_in: str, out: str) -> str:
    """out with the author's marks of text_in put back: a word marked in text_in keeps exactly those marks, the
    server's mark on it dropped (the server drops a mark on a one-vowel word: сѐ came back се). When the texts differ
    in more than GRAVE marks (numbers written as words), the marks move word by word (_keep_given_by_word)."""
    plain, given = split_marks(text_in)
    plain_out, marks = split_marks(out)
    if not given:
        return out
    if plain != plain_out:
        return _keep_given_by_word(text_in, out)
    for m in LETTERS.finditer(plain):
        span = set(range(m.start(), m.end()))
        if span & given:
            marks = (marks - span) | (span & given)
    return "".join(c + GRAVE if i in marks else c for i, c in enumerate(plain))


def _word_key(word: str) -> str:
    return word.replace(GRAVE, "").casefold()


def _given_marks_by_place(words_in: list[re.Match], words_out: list[re.Match]) -> dict[int, set[int]]:
    """{index in words_out: the mark positions of the author's word}: the n-th occurrence of a word in words_in pairs
    with its n-th occurrence in words_out; a word that occurs a different number of times on the two sides is
    ambiguous and left out."""
    places_out: dict[str, list[int]] = {}
    for i, w in enumerate(words_out):
        places_out.setdefault(_word_key(w.group(0)), []).append(i)
    keys_in = [_word_key(w.group(0)) for w in words_in]
    seen: dict[str, int] = {}
    put = {}
    for w, key in zip(words_in, keys_in):
        n = seen.get(key, 0)
        seen[key] = n + 1
        if GRAVE in w.group(0) and keys_in.count(key) == len(places_out.get(key, [])):
            put[places_out[key][n]] = split_marks(w.group(0))[1]
    return put


def _keep_given_by_word(text_in: str, out: str) -> str:
    """out with the marks of each marked word of text_in moved onto the same word in out, for an out whose words
    differ from text_in's (bgmstress writes numbers as words). The letters and their case are always out's."""
    words_out = list(MARKED_WORD.finditer(out))
    put = _given_marks_by_place(list(MARKED_WORD.finditer(text_in)), words_out)
    for i in sorted(put, reverse=True):
        w = words_out[i]
        letters = split_marks(w.group(0))[0]
        marked = "".join(c + GRAVE if j in put[i] else c for j, c in enumerate(letters))
        out = out[:w.start()] + marked + out[w.end():]
    return out
