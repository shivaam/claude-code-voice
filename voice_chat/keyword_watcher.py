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
        """Return a KeywordHit if the tail of the buffer matches either phrase.

        Checks the interrupt phrase first (it's semantically more urgent).
        """
        raw = " ".join(s.text for s in buffer)
        tail_text = _normalize(raw)
        if not tail_text:
            log.info("[keyword] check: empty buffer")
            return None
        tail_words = tail_text.split()
        last_n_commit = " ".join(tail_words[-len(self._commit_words):]) if len(tail_words) >= len(self._commit_words) else None
        last_n_interrupt = " ".join(tail_words[-len(self._interrupt_words):]) if len(tail_words) >= len(self._interrupt_words) else None

        commit_dist = Levenshtein.distance(last_n_commit, self.commit) if last_n_commit else -1
        interrupt_dist = Levenshtein.distance(last_n_interrupt, self.interrupt) if last_n_interrupt else -1

        log.info(
            "[keyword] check: raw=%r norm_tail=%r n_words=%d commit_tail=%r dist_to_commit=%d/%d interrupt_tail=%r dist_to_interrupt=%d/%d",
            raw[-120:],
            tail_text[-120:],
            len(tail_words),
            last_n_commit,
            commit_dist,
            self.max_edits,
            last_n_interrupt,
            interrupt_dist,
            self.max_edits,
        )

        # Check interrupt first (higher priority)
        hit = self._match_at_tail(tail_words, self._interrupt_words)
        if hit is not None:
            log.info("[keyword] -> INTERRUPT hit (matched_words=%d)", hit)
            return KeywordHit(
                kind=KeywordKind.INTERRUPT,
                phrase=self.interrupt,
                matched_words=hit,
            )

        hit = self._match_at_tail(tail_words, self._commit_words)
        if hit is not None:
            log.info("[keyword] -> COMMIT hit (matched_words=%d)", hit)
            return KeywordHit(
                kind=KeywordKind.COMMIT,
                phrase=self.commit,
                matched_words=hit,
            )

        log.info("[keyword] -> no match")
        return None

    def _match_at_tail(
        self, tail_words: list[str], phrase_words: list[str]
    ) -> int | None:
        """Check if the last len(phrase_words) words of tail match the phrase.

        Returns the number of tail words consumed if matched, else None.
        Uses Levenshtein distance on the joined string form.
        """
        n = len(phrase_words)
        if len(tail_words) < n:
            return None
        candidate = " ".join(tail_words[-n:])
        target = " ".join(phrase_words)
        distance = Levenshtein.distance(candidate, target)
        if distance <= self.max_edits:
            return n
        return None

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
