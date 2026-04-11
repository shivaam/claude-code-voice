from voice_chat.keyword_watcher import KeywordWatcher, KeywordKind
from voice_chat.state import TranscribedSegment


def seg(text: str) -> TranscribedSegment:
    return TranscribedSegment(text=text, start=0.0, end=1.0)


def test_exact_commit_at_tail():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    buf = [seg("I'm thinking about this problem"), seg("tiger go")]
    hit = kw.check(buf)
    assert hit is not None
    assert hit.kind == KeywordKind.COMMIT


def test_exact_interrupt_at_tail():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    buf = [seg("wait tiger stop")]
    hit = kw.check(buf)
    assert hit is not None
    assert hit.kind == KeywordKind.INTERRUPT


def test_no_keyword_returns_none():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    buf = [seg("the scheduler handles retries by")]
    assert kw.check(buf) is None


def test_commit_in_middle_not_matched():
    # Only match at the tail — if the phrase appears in the middle, ignore it.
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    buf = [seg("tiger go is my keyword"), seg("but I am still thinking")]
    assert kw.check(buf) is None


def test_case_insensitive():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    buf = [seg("Tiger Go")]
    hit = kw.check(buf)
    assert hit is not None
    assert hit.kind == KeywordKind.COMMIT


def test_strip_punctuation():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    buf = [seg("okay, tiger go!")]
    hit = kw.check(buf)
    assert hit is not None
    assert hit.kind == KeywordKind.COMMIT


def test_strip_commit_phrase_from_buffer():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    buf = [seg("so my question is what happens next tiger go")]
    hit = kw.check(buf)
    assert hit is not None
    cleaned = kw.strip_phrase(buf, hit)
    joined = " ".join(s.text for s in cleaned).strip()
    assert joined == "so my question is what happens next"


def test_fuzzy_one_edit_hit():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    # "tyger go" — one substitution
    buf = [seg("okay tyger go")]
    hit = kw.check(buf)
    assert hit is not None
    assert hit.kind == KeywordKind.COMMIT


def test_fuzzy_two_edits_hit():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    # "tiger gp" — one substitution, well within budget
    buf = [seg("tiger gp")]
    hit = kw.check(buf)
    assert hit is not None


def test_fuzzy_too_many_edits_miss():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    # "lager grow" — too many edits from "tiger go"
    buf = [seg("the lager grow")]
    assert kw.check(buf) is None


def test_fuzzy_boundary_zero_edits():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=0)
    # No edit budget; fuzzy becomes exact
    assert kw.check([seg("tiger go")]) is not None
    assert kw.check([seg("tyger go")]) is None


def test_best_match_wins_when_both_fuzzy_match():
    """Regression: the original bug where 'tiger go' (commit, distance 0)
    lost to 'tiger stop' (interrupt, distance 3) because interrupt was
    checked first. Fix: pick the phrase with the smaller distance."""
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=5)
    # User said "tiger go" — should fire COMMIT (distance 0), not INTERRUPT (distance 3)
    hit = kw.check([seg("tiger go")])
    assert hit is not None
    assert hit.kind == KeywordKind.COMMIT


def test_interrupt_wins_when_it_is_closer():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=5)
    # User said "tiger stop" — should fire INTERRUPT (distance 0)
    hit = kw.check([seg("please tiger stop")])
    assert hit is not None
    assert hit.kind == KeywordKind.INTERRUPT


def test_commit_wins_on_tie():
    # Degenerate case: both phrases identical. Commit wins on tie for safety.
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger go", max_edits=2)
    hit = kw.check([seg("tiger go")])
    assert hit is not None
    assert hit.kind == KeywordKind.COMMIT


def test_single_word_trigger():
    # User wants single-word triggers like "happy"
    kw = KeywordWatcher(commit="tiger go", interrupt="happy", max_edits=2)
    hit = kw.check([seg("I am so tired happy")])
    assert hit is not None
    assert hit.kind == KeywordKind.INTERRUPT
    assert hit.matched_words == 1
