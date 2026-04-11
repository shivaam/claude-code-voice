"""Parse Claude's markdown response into (narration, code_blocks).

Narration goes to TTS. Code blocks are rendered to the terminal. Inline
code is unwrapped and kept in the narration. Markdown structural syntax
(headers, bullets, bold, etc.) is stripped so TTS reads natural prose.
"""
from __future__ import annotations

from dataclasses import dataclass

import mistune


@dataclass
class CodeBlock:
    language: str
    code: str


@dataclass
class ParsedResponse:
    narration: str
    code_blocks: list[CodeBlock]


_CODE_MARKER = "  here's a snippet you can see on screen.  "


def _render_ast_to_text(tokens: list, code_blocks: list[CodeBlock]) -> str:
    """Walk mistune's AST, producing plain narration text.

    Code blocks are extracted to `code_blocks` (mutated in place) and
    replaced with a short spoken marker in the narration.
    """
    parts: list[str] = []
    for token in tokens:
        ttype = token.get("type", "")
        if ttype in ("block_code", "fenced_code"):
            lang = token.get("attrs", {}).get("info", "") or ""
            code = token.get("raw", "")
            if not code and "children" in token:
                code = "".join(
                    child.get("raw", "") for child in token.get("children", [])
                )
            code_blocks.append(CodeBlock(language=lang.strip(), code=code))
            parts.append(_CODE_MARKER)
        elif ttype == "blank_line":
            parts.append(" ")
        elif ttype in ("paragraph", "heading"):
            parts.append(
                _render_ast_to_text(token.get("children", []), code_blocks)
            )
            parts.append(". ")
        elif ttype == "text":
            parts.append(token.get("raw", ""))
        elif ttype == "codespan":
            # Inline code: keep the content (already unwrapped in mistune AST)
            parts.append(token.get("raw", ""))
        elif ttype in ("emphasis", "strong"):
            parts.append(
                _render_ast_to_text(token.get("children", []), code_blocks)
            )
        elif ttype == "list":
            parts.append(
                _render_ast_to_text(token.get("children", []), code_blocks)
            )
        elif ttype == "list_item":
            # Flatten: just inner text with a trailing period
            inner = _render_ast_to_text(token.get("children", []), code_blocks)
            parts.append(inner.strip())
            parts.append(". ")
        elif ttype == "block_text":
            parts.append(
                _render_ast_to_text(token.get("children", []), code_blocks)
            )
        elif ttype in ("linebreak", "softbreak"):
            parts.append(" ")
        elif ttype == "link":
            parts.append(
                _render_ast_to_text(token.get("children", []), code_blocks)
            )
        elif "children" in token:
            parts.append(
                _render_ast_to_text(token.get("children", []), code_blocks)
            )
    return "".join(parts)


def parse(markdown: str) -> ParsedResponse:
    """Parse Claude's markdown response.

    Returns:
        ParsedResponse with .narration (speakable text) and .code_blocks
        (list of CodeBlock to print to terminal).
    """
    md = mistune.create_markdown(renderer="ast")
    tokens = md(markdown)
    code_blocks: list[CodeBlock] = []
    narration = _render_ast_to_text(tokens, code_blocks)
    # Tidy whitespace and collapse multiple periods
    narration = " ".join(narration.split())
    # Collapse ".." → "." and trim dangling periods
    while " . " in narration:
        narration = narration.replace(" . ", ". ")
    narration = narration.strip(". ").strip()
    return ParsedResponse(narration=narration, code_blocks=code_blocks)
