import asyncio

from voice_chat.state import State, Event, ConversationState, TranscribedSegment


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
