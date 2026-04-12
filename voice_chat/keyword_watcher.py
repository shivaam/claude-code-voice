"""Keyword detection on the rolling transcript buffer.

Matches only at the tail of the buffer, with normalization (lowercase,
punctuation stripped) and a configurable Levenshtein distance tolerance.
"""
from __future__ import annotations

import logging
import re
import string
from dataclasses import dataclass
from enum import Enum, auto

from rapidfuzz.distance import Levenshtein

from voice_chat.state import TranscribedSegment

log = logging.getLogger(__name__)


class KeywordKind(Enum):
    COMMIT = auto()
    INTERRUPT = auto()


@dataclass(frozen=True)
class KeywordHit:
    kind: KeywordKind
    phrase: str           # the phrase we were looking for
    matched_words: int    # number of words at the tail consumed by the match


_PUNCT_RE = re.compile(f"[{re.escape(string.punctuation)}]")


def _normalize(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    text = text.lower()
    text = _PUNCT_RE.sub(" ", text)
    return " ".join(text.split())


class KeywordWatcher:
    def __init__(self, commit: str, interrupt: str, max_edits: int) -> None:
        self.commit = _normalize(commit)
        self.interrupt = _normalize(interrupt)
        self.max_edits = max_edits
        self._commit_words = self.commit.split()
        self._interrupt_words = self.interrupt.split()

    def check(self, buffer: list[TranscribedSegment]) -> KeywordHit | None:
        """Return the BEST matching KeywordHit at the tail of the buffer.

        When multiple keywords fuzzy-match within max_edits, returns the one
        with the smaller Levenshtein distance. On ties, COMMIT wins (it is
        the more common case; INTERRUPT should require clear intent).
        """
        raw = " ".join(s.text for s in buffer)
        tail_text = _normalize(raw)
        if not tail_text:
            log.debug("[keyword] check: empty buffer")
            return None
        tail_words = tail_text.split()

        commit = self._fuzzy_match(tail_words, self._commit_words, self.commit)
        interrupt = self._fuzzy_match(tail_words, self._interrupt_words, self.interrupt)

        log.debug(
            "[keyword] check: tail=%r commit=%s interrupt=%s (max_edits=%d)",
            tail_text[-120:],
            commit,
            interrupt,
            self.max_edits,
        )

        # Pick the best match: lower distance wins; on tie, prefer COMMIT.
        best: tuple[int, KeywordKind, str, int] | None = None
        if commit is not None:
            d, n = commit
            best = (d, KeywordKind.COMMIT, self.commit, n)
        if interrupt is not None:
            d, n = interrupt
            if best is None or d < best[0]:
                best = (d, KeywordKind.INTERRUPT, self.interrupt, n)

        if best is None:
            log.debug("[keyword] -> no match")
            return None

        dist, kind, phrase, matched = best
        log.debug(
            "[keyword] -> %s hit (distance=%d, matched_words=%d)",
            kind.name,
            dist,
            matched,
        )
        return KeywordHit(kind=kind, phrase=phrase, matched_words=matched)

    def _fuzzy_match(
        self,
        tail_words: list[str],
        phrase_words: list[str],
        phrase_str: str,
    ) -> tuple[int, int] | None:
        """Return (distance, n_matched_words) if the phrase fuzzy-matches
        the tail within max_edits, else None."""
        n = len(phrase_words)
        if len(tail_words) < n:
            return None
        candidate = " ".join(tail_words[-n:])
        target = " ".join(phrase_words)
        distance = Levenshtein.distance(candidate, target)
        if distance <= self.max_edits:
            return (distance, n)
        return None

    def check_interrupt_anywhere(self, segment: TranscribedSegment) -> bool:
        """Scan the segment for the interrupt phrase anywhere (not just tail).

        Used during SPEAKING state to detect barge-in: the user may say
        'happy' (or the interrupt keyword) at the start of their new utterance,
        not the end.
        """
        text = _normalize(segment.text)
        words = text.split()
        n = len(self._interrupt_words)
        if len(words) < n:
            return False
        target = " ".join(self._interrupt_words)
        for i in range(len(words) - n + 1):
            candidate = " ".join(words[i : i + n])
            if Levenshtein.distance(candidate, target) <= self.max_edits:
                log.debug(
                    "[keyword] interrupt found at word-pos %d in segment %r",
                    i,
                    segment.text,
                )
                return True
        return False

    def _match_at_tail(
        self, tail_words: list[str], phrase_words: list[str]
    ) -> int | None:
        """Legacy helper kept for backwards compatibility with tests."""
        result = self._fuzzy_match(tail_words, phrase_words, "")
        return result[1] if result is not None else None

    def strip_phrase(
        self, buffer: list[TranscribedSegment], hit: KeywordHit
    ) -> list[TranscribedSegment]:
        """Return a new buffer with the matched phrase removed from the tail.

        Works at whole-word granularity. The last N normalized words are
        removed (where N = hit.matched_words). Because segments are distinct
        TranscribedSegment objects, we may need to trim the final segment's
        text or drop it entirely.
        """
        # Walk segments from the end, accumulating words in reverse until we
        # have consumed hit.matched_words worth of normalized words.
        words_to_remove = hit.matched_words
        result = [s for s in buffer]

        while words_to_remove > 0 and result:
            last = result[-1]
            last_words = _normalize(last.text).split()
            if len(last_words) <= words_to_remove:
                # Drop the whole segment
                words_to_remove -= len(last_words)
                result.pop()
            else:
                # Trim the segment: keep all but the last `words_to_remove` words
                # We use the original (unnormalized) text and split on whitespace.
                orig_words = last.text.split()
                kept = orig_words[: len(orig_words) - words_to_remove]
                trimmed_text = " ".join(kept)
                result[-1] = TranscribedSegment(
                    text=trimmed_text,
                    start=last.start,
                    end=last.end,
                )
                words_to_remove = 0
        return result


def fuzzy_match_distance(text: str, phrase: str) -> int:
    """Return the Levenshtein distance between the tail of ``text`` and
    ``phrase``, after normalizing both (lowercase, punctuation-stripped,
    whitespace-collapsed).

    The "tail" is the last N words of ``text``, where N = word count of
    ``phrase``. This mirrors the matcher's commit-phrase check.

    Returns a large sentinel (999) if ``text`` has fewer words than
    ``phrase``.

    Used by the practice mode to show users how close their utterance was
    to each trigger phrase without having to run the full matcher.
    """
    from rapidfuzz.distance import Levenshtein
    text_norm = _normalize(text)
    phrase_norm = _normalize(phrase)
    if not text_norm or not phrase_norm:
        return 999
    text_words = text_norm.split()
    phrase_words = phrase_norm.split()
    n = len(phrase_words)
    if len(text_words) < n:
        return 999
    candidate = " ".join(text_words[-n:])
    target = " ".join(phrase_words)
    return Levenshtein.distance(candidate, target)
