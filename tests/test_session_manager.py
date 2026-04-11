import pytest

from voice_chat.session_manager import (
    SessionManager,
    SessionNotFound,
)
from tests.conftest import make_session_jsonl


def test_resolve_by_uuid_hit(fake_claude_projects, tmp_path):
    proj = fake_claude_projects / "-Users-me-workspace-foo"
    uuid = "abc-123-def-4567-8901"
    make_session_jsonl(proj, uuid, "tell me about airflow")
    sm = SessionManager(
        pointer_path=tmp_path / "ptr",
        claude_projects_dir=fake_claude_projects,
    )
    resolved = sm.resolve(uuid)
    assert resolved == uuid


def test_resolve_by_uuid_miss(fake_claude_projects, tmp_path):
    sm = SessionManager(
        pointer_path=tmp_path / "ptr",
        claude_projects_dir=fake_claude_projects,
    )
    with pytest.raises(SessionNotFound):
        sm.resolve("nonexistent-uuid-1234-5678")


def test_resolve_from_pointer_file(fake_claude_projects, tmp_path):
    proj = fake_claude_projects / "-Users-me-workspace-foo"
    uuid = "pointer-uuid-9999-aaaa"
    make_session_jsonl(proj, uuid, "hello")
    pointer = tmp_path / "ptr"
    pointer.write_text(uuid)
    sm = SessionManager(
        pointer_path=pointer,
        claude_projects_dir=fake_claude_projects,
    )
    resolved = sm.resolve(None)
    assert resolved == uuid


def test_resolve_no_arg_no_pointer_raises(fake_claude_projects, tmp_path):
    sm = SessionManager(
        pointer_path=tmp_path / "ptr_missing",
        claude_projects_dir=fake_claude_projects,
    )
    with pytest.raises(SessionNotFound):
        sm.resolve(None)


def test_list_recent_sorts_by_mtime(fake_claude_projects, tmp_path):
    proj = fake_claude_projects / "-Users-me-workspace-foo"
    make_session_jsonl(proj, "old-uuid-1111", "old conversation", mtime=1000.0)
    make_session_jsonl(proj, "new-uuid-2222", "new conversation", mtime=2000.0)
    make_session_jsonl(proj, "mid-uuid-1500", "middle conversation", mtime=1500.0)
    sm = SessionManager(
        pointer_path=tmp_path / "ptr",
        claude_projects_dir=fake_claude_projects,
    )
    sessions = sm.list_recent(limit=10)
    uuids = [s.uuid for s in sessions]
    assert uuids == ["new-uuid-2222", "mid-uuid-1500", "old-uuid-1111"]


def test_list_recent_respects_limit(fake_claude_projects, tmp_path):
    proj = fake_claude_projects / "-Users-me-workspace-foo"
    for i in range(5):
        make_session_jsonl(proj, f"uuid-{i}-9999", f"conv {i}", mtime=float(i))
    sm = SessionManager(
        pointer_path=tmp_path / "ptr",
        claude_projects_dir=fake_claude_projects,
    )
    sessions = sm.list_recent(limit=3)
    assert len(sessions) == 3
    assert [s.uuid for s in sessions] == ["uuid-4-9999", "uuid-3-9999", "uuid-2-9999"]


def test_session_info_has_preview(fake_claude_projects, tmp_path):
    proj = fake_claude_projects / "-Users-me-workspace-foo"
    make_session_jsonl(proj, "xxx-1111-2222", "tell me about airflow scheduler", mtime=1.0)
    sm = SessionManager(
        pointer_path=tmp_path / "ptr",
        claude_projects_dir=fake_claude_projects,
    )
    sessions = sm.list_recent()
    assert len(sessions) == 1
    assert "airflow" in sessions[0].preview.lower()


def test_resolve_updates_pointer(fake_claude_projects, tmp_path):
    proj = fake_claude_projects / "-Users-me-workspace-foo"
    uuid = "new-pointer-uuid-3333"
    make_session_jsonl(proj, uuid, "hi")
    pointer = tmp_path / "ptr"
    sm = SessionManager(
        pointer_path=pointer,
        claude_projects_dir=fake_claude_projects,
    )
    sm.resolve(uuid)
    assert pointer.read_text().strip() == uuid


def test_resolve_by_search_term(fake_claude_projects, tmp_path):
    proj = fake_claude_projects / "-Users-me-workspace-foo"
    make_session_jsonl(proj, "old-uuid-1111", "tell me about airflow", mtime=1000.0)
    make_session_jsonl(proj, "new-uuid-2222", "explain flink windowing", mtime=2000.0)
    sm = SessionManager(
        pointer_path=tmp_path / "ptr",
        claude_projects_dir=fake_claude_projects,
    )
    resolved = sm.resolve("airflow")
    assert resolved == "old-uuid-1111"


def test_resolve_search_no_match_raises(fake_claude_projects, tmp_path):
    proj = fake_claude_projects / "-Users-me-workspace-foo"
    make_session_jsonl(proj, "xxx-1111", "unrelated content", mtime=1.0)
    sm = SessionManager(
        pointer_path=tmp_path / "ptr",
        claude_projects_dir=fake_claude_projects,
    )
    with pytest.raises(SessionNotFound):
        sm.resolve("nonexistent search term")
