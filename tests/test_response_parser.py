from voice_chat.response_parser import parse, ParsedResponse, CodeBlock


def test_plain_text_no_code():
    r = parse("Good question. What do you think happens next?")
    assert r.code_blocks == []
    assert "Good question" in r.narration
    assert "think happens next" in r.narration


def test_single_fenced_code_block():
    markdown = (
        "Here's the function:\n\n"
        "```python\n"
        "def hello():\n"
        "    return 1\n"
        "```\n\n"
        "What does it return?"
    )
    r = parse(markdown)
    assert len(r.code_blocks) == 1
    assert r.code_blocks[0].language == "python"
    assert "def hello()" in r.code_blocks[0].code
    # Code should NOT be in narration
    assert "def hello()" not in r.narration
    # Narration should still have the surrounding prose
    assert "Here's the function" in r.narration
    assert "What does it return" in r.narration


def test_inline_code_stays_in_narration_unwrapped():
    r = parse("Call `task.retry()` to retry the task.")
    assert r.code_blocks == []
    # Backticks stripped
    assert "task.retry()" in r.narration
    assert "`" not in r.narration


def test_code_block_marker_injected():
    markdown = (
        "Consider this:\n\n```python\nx = 1\n```\n\nThat's the simplest case."
    )
    r = parse(markdown)
    # Some marker was injected where the code block was
    low = r.narration.lower()
    assert "code" in low or "snippet" in low or "screen" in low
    # Code not in narration
    assert "x = 1" not in r.narration


def test_multiple_code_blocks():
    markdown = (
        "First:\n\n```python\na = 1\n```\n\n"
        "Then:\n\n```python\nb = 2\n```\n\nDone."
    )
    r = parse(markdown)
    assert len(r.code_blocks) == 2
    assert r.code_blocks[0].code.strip() == "a = 1"
    assert r.code_blocks[1].code.strip() == "b = 2"
    assert "First" in r.narration
    assert "Then" in r.narration
    assert "Done" in r.narration


def test_code_block_without_language():
    markdown = "Look:\n\n```\nplain text\n```\n\nSee?"
    r = parse(markdown)
    assert len(r.code_blocks) == 1
    assert r.code_blocks[0].language == ""


def test_headers_stripped_from_narration():
    markdown = "# Title\n\nSome thought here."
    r = parse(markdown)
    # The narration should contain the body but not markdown # syntax
    assert "Some thought" in r.narration
    assert "#" not in r.narration


def test_bullet_lists_flattened():
    markdown = (
        "Here are some reasons:\n"
        "- first reason\n"
        "- second reason\n"
        "- third reason"
    )
    r = parse(markdown)
    # All content preserved, but no bullet markers
    assert "first reason" in r.narration
    assert "second reason" in r.narration
    assert "third reason" in r.narration
    assert "- " not in r.narration
