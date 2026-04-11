import asyncio

from voice_chat.state import (
    State,
    Event,
    ConversationState,
    TranscribedSegment,
    is_hallucination,
)


def test_states_are_distinct():
    assert State.IDLE != State.LISTENING
    assert len({s for s in State}) == 5


def test_events_are_distinct():
    assert len({e for e in Event}) == 8


def test_conversation_state_defaults():
    cs = ConversationState(session_id="abc-123")
    assert cs.state == State.IDLE
    assert cs.transcript_buffer == []
    assert cs.session_id == "abc-123"
    assert cs.tts_task is None


def test_transcribed_segment_fields():
    seg = TranscribedSegment(text="hello world", start=0.0, end=1.2)
    assert seg.text == "hello world"
    assert seg.end > seg.start


def test_hallucination_detects_repeated_you():
    # Classic Whisper failure: long string of "you"
    text = "you " * 100
    assert is_hallucination(text) is True


def test_hallucination_detects_repeated_thank_you():
    text = "Thank you. " * 30
    assert is_hallucination(text) is True


def test_hallucination_ignores_short_utterances():
    # Short single-word or few-word output should never be flagged
    assert is_hallucination("you") is False
    assert is_hallucination("yes please") is False
    assert is_hallucination("tiger go") is False


def test_hallucination_allows_normal_speech():
    text = (
        "I think the scheduler handles retries by checking the task state "
        "and re-queueing it if the previous run failed for a retriable reason."
    )
    assert is_hallucination(text) is False


def test_hallucination_allows_moderate_repetition():
    # Some words will repeat naturally in real speech; don't be too aggressive
    text = "I think that I think that is a good point and I think that works"
    assert is_hallucination(text) is False
