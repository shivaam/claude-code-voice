"""UI backend factory.

Selects which concrete ``UIBackend`` to instantiate based on config.
"""
from __future__ import annotations

import logging

from voice_chat.config import UiCfg
from voice_chat.interfaces import UIBackend

log = logging.getLogger(__name__)


def create_ui(cfg: UiCfg) -> UIBackend:
    """Return the UI backend selected by config.

    Supported backends:
        "textual"    — full TUI with scrollback, keyboard shortcuts, etc.
                       (NEW default; built on Textual framework)
        "rich-live"  — original v1 UI using rich.live.Live
                       (legacy fallback; lacks scrollback)

    Unknown values fall back to rich-live with a warning.
    """
    backend = getattr(cfg, "backend", "textual")

    if backend == "web":
        # WebUI is created per-session in web/server.py, not via factory.
        # This branch exists only for completeness; the factory is not
        # called in the web path.
        log.warning("[ui] 'web' backend must be created per-session; use server.py")
        from voice_chat.ui.rich_live import RichLiveUI
        return RichLiveUI()

    if backend == "textual":
        try:
            from voice_chat.ui.textual_ui import TextualUI
            log.info("[ui] using textual backend")
            return TextualUI()
        except ImportError as e:
            log.error(
                "[ui] backend=textual requested but textual not installed "
                "(%s); falling back to rich-live. Install with: "
                "uv pip install textual",
                e,
            )
            # fall through to rich-live

    if backend not in ("rich-live", "textual", "web"):
        log.warning("[ui] unknown backend %r; using rich-live", backend)

    from voice_chat.ui.rich_live import RichLiveUI
    log.info("[ui] using rich-live backend")
    return RichLiveUI()
