# Web UI Polish — Visual Refresh + Keyword UX

**Date:** 2026-04-12
**Status:** Draft design, awaiting user review
**Depends on:** `2026-04-11-web-ui-design.md` (Phase 1 complete)

---

## Goals

Three related improvements to the web UI that just shipped:

1. **Visual refresh** — the current dark-gray GitHub palette is functional but sterile. Make it feel more like a tool you want to spend 45 minutes learning in.
2. **In-app keyword editing** — change commit/interrupt triggers without editing `~/.config/voice-chat/config.toml` by hand.
3. **Keyword practice mode** — say the keyword and see (a) what Whisper heard, (b) whether the fuzzy matcher would have fired commit vs interrupt vs neither, (c) the Levenshtein distance to each. Catches problems like `hips → happy` before they break a session.

All three are frontend + backend additions. **The existing WebSocket conversation protocol does NOT change** — these features live on separate REST endpoints and/or a new WS path. Swapping the UI later remains straightforward.

---

## Feature 1: Visual refresh

### Current state (GitHub dark)

```
--bg: #0d1117        (near-black cool gray)
--text: #e6edf3      (neutral white)
--user: #3fb950      (GitHub green)
--claude: #58a6ff    (GitHub blue)
--border: #30363d    (cool gray)
```

Functional, familiar to developers, but it reads as "terminal replica." For a learning tool that you sit with for an hour, warmth matters.

### Proposed direction: "Warm synthpop"

Dark background to stay easy on the eyes during long sessions, but palette shifted toward warmer hues with real saturation for the accent roles.

```css
:root {
    /* Base */
    --bg:           #0f0820;   /* deep violet-navy — warmer than gray */
    --bg-elevated:  #1a0f35;   /* cards, code blocks, input bar */
    --bg-code:      #1a0f35;   /* code block surface */
    --border:       #2d1b4e;   /* subtle violet borders */
    --border-hover: #4a2d7a;   /* on hover / focus */

    /* Text */
    --text:         #f4f0ff;   /* warm white */
    --text-dim:     #9994b8;   /* muted lavender */

    /* Speaker accents */
    --user-color:   #4ade80;   /* mint green — familiar but brighter */
    --claude-color: #ff9ec7;   /* warm pink — conversational, not cold */
    --code-color:   #7dd3fc;   /* electric sky blue for code blocks */

    /* State colors */
    --state-idle:   #9994b8;   /* muted lavender */
    --state-listen: #4ade80;   /* mint + soft pulsing glow */
    --state-send:   #fbbf24;   /* amber */
    --state-speak:  #ff9ec7;   /* warm pink + glow */
    --state-error:  #ff6b6b;   /* coral red */

    /* Accents */
    --accent:       #bc8cff;   /* violet — links, focus rings */
    --accent-warm:  #fda4af;   /* coral — secondary actions */
}
```

### What changes visually

| Element | Before | After |
|---|---|---|
| Background | Flat near-black | Deep violet-navy with a very subtle radial gradient wash toward the top-center (creates depth without noise) |
| Card/code surfaces | Gray slab | Elevated violet with 1px violet border and 4-8px shadow |
| State dot | 2×2 px dot, flat color | 10×10 px dot, soft glow (box-shadow), subtle pulse animation on LISTENING and SPEAKING |
| User turn label | "You" in small green | "You" in mint, slightly bolder, with a tiny colored bar to the left of the message |
| Claude turn label | "Claude" in small blue | "Claude" in warm pink, same colored-bar pattern |
| Code blocks | Gray with quiet border | Violet surface, faint sky-blue left border (matches `--code-color`), copy button animates in on hover |
| Corners | Minimal rounding | 8px default, 16px on the card-style containers |
| Transitions | None | 150ms ease on color changes and state transitions only — never on content (content appears instantly) |
| Typography | system-ui 14px | Inter (fallback to system-ui) at 15px body, 13px UI chrome; tighter line-height (1.5) |
| Focus rings | Browser default | Custom violet glow so keyboard nav looks deliberate |

### Animations (restrained)

- State dot on LISTENING: pulses with a 1.5s sinusoidal opacity cycle on the glow (not the dot itself — dot stays solid, halo breathes).
- State dot on SPEAKING: same but pink.
- No content animations: messages appear instantly when they arrive. Animating them in feels laggy when you're speaking quickly.
- Session picker cards: 100ms background tint on hover. That's it.

### Non-goals for v1.1

- No light theme yet. Ship dark; add light later if anyone asks.
- No user-customizable colors.
- No multi-pane layout change — still single-column conversation.

---

## Feature 2: In-app keyword editing

### UX

A gear icon in the session header (top-right corner). Clicking it opens a modal with:

```
┌─ Settings ──────────────────────────────────┐
│                                              │
│  Trigger keywords                            │
│                                              │
│  Commit (end your turn)                      │
│  [ tiger go                           ]      │
│  Claude sees your turn and responds.         │
│                                              │
│  Interrupt (stop Claude mid-response)        │
│  [ stop tiger                         ]      │
│  Cuts TTS, takes you back to listening.      │
│                                              │
│  Fuzzy tolerance (max edits)                 │
│  [ 3 ]  (1-5 recommended)                    │
│                                              │
│  [ Test keywords ]           [ Save ]  [X]   │
│                                              │
└──────────────────────────────────────────────┘
```

**Save** button writes to `~/.config/voice-chat/config.toml` and tells the user "restart session for changes to take effect" (simpler than hot-updating KeywordWatcher mid-session). The current conversation stays on the old keywords until the user clicks the back button and re-enters.

**Test keywords** button launches Feature 3 (practice mode) with the current input values — even before saving, you can see if Whisper hears them correctly.

### Backend

Two new REST endpoints:

```
GET  /api/settings
→ {
    "triggers": {
        "commit": "tiger go",
        "interrupt": "stop tiger",
        "fuzzy_max_edits": 3
    }
  }

POST /api/settings
Body: { "triggers": { "commit": "...", "interrupt": "...", "fuzzy_max_edits": N } }
→ { "ok": true, "requires_restart": true }
```

Implementation: read / write the same `[triggers]` section of the config TOML that the CLI uses. Validation: non-empty strings, `fuzzy_max_edits` in `[0, 10]`.

No hot-reload of the running KeywordWatcher — that would mean threading the settings into the ConversationLoop mid-session. Not worth the complexity for a setting changed once a week.

### Frontend

`web/src/components/SettingsModal.tsx` — modal overlay with form. Uses plain state, `fetch` for GET/POST. The existing session header gets a gear icon that toggles the modal open.

---

## Feature 3: Keyword practice mode

### UX

From the settings modal, click **Test keywords** (or a dedicated **Practice** button on the session picker page). A panel appears:

```
┌─ Practice ─────────────────────────────────┐
│                                             │
│  Commit phrase: "tiger go"                  │
│                                             │
│  Say the commit phrase now.                 │
│  We'll show you what Whisper heard and      │
│  whether the fuzzy matcher would fire.      │
│                                             │
│  [🎙 Listening...]                          │
│                                             │
│  ────────────────────────────────────       │
│                                             │
│  Results:                                   │
│                                             │
│  Attempt 1                                  │
│  Heard:  "tiger go"                         │
│  Commit:    distance 0 / 3   ✓ MATCH        │
│  Interrupt: distance 7 / 3   —              │
│                                             │
│  Attempt 2                                  │
│  Heard:  "tyger go"                         │
│  Commit:    distance 1 / 3   ✓ MATCH        │
│  Interrupt: distance 8 / 3   —              │
│                                             │
│  Attempt 3                                  │
│  Heard:  "tie her go"                       │
│  Commit:    distance 4 / 3   ✗ NO MATCH     │
│  Interrupt: distance 8 / 3   —              │
│                                             │
│  Switch to interrupt phrase:                │
│  [ Test "stop tiger" ]      [ Done ]        │
│                                             │
└─────────────────────────────────────────────┘
```

You speak, the backend transcribes and runs the fuzzy matcher against BOTH trigger phrases (commit and interrupt, since real sessions can see either), and shows the result. You can try multiple times to see consistency. The "switch" button flips to testing the other phrase (useful context — makes sure your commit phrase doesn't accidentally match interrupt under Whisper's mishearings).

### Backend

New WebSocket endpoint:

```
WS /ws/practice?commit=tiger+go&interrupt=stop+tiger&max_edits=3
```

Protocol (binary frames in; JSON frames out — same as the main WS for consistency):

**Browser → Backend (binary):**
- Raw Float32 PCM at 16 kHz (same AudioWorklet output as the main session)

**Backend → Browser (JSON):**
```jsonc
// When VAD detects an utterance end
{
  "type": "practice_result",
  "attempt": 3,
  "heard": "tie her go",
  "commit": { "distance": 4, "threshold": 3, "matched": false },
  "interrupt": { "distance": 8, "threshold": 3, "matched": false }
}

// Errors, state changes as needed
{ "type": "error", "message": "..." }
```

Pipeline internals:
- `WebSocketAudioSource` + silero-VAD (same as main session)
- `faster-whisper` or `mlx-whisper` transcribes
- Compute Levenshtein distance to both trigger phrases (reuse `keyword_watcher._fuzzy_match` logic — extract it to a public helper if not already)
- Send `practice_result` JSON back
- No LLM, no TTS

Implementation file: `voice_chat/web/practice.py` (new) — FastAPI WebSocket handler. Reuses `voice_chat.audio.websocket_source.WebSocketAudioSource` and `voice_chat.stt.*` unchanged.

### Frontend

`web/src/components/PracticePanel.tsx` — React component opened from the settings modal or session picker. Connects to `/ws/practice?...` with the user's proposed keywords. Mic capture uses the same `useAudioCapture` hook as the main session. Displays each attempt as it arrives.

---

## Implementation order

Given the three features are independent, ship them in increasing-effort order:

1. **Visual refresh** (Feature 1) — ~1 hour, low risk, immediately visible.
2. **Keyword settings UI** (Feature 2) — ~2 hours, small REST endpoints + a modal.
3. **Practice mode** (Feature 3) — ~3 hours, new WS path + new component.

Each phase ships independently. After each, the user sees an obvious improvement.

---

## File changes summary

### Feature 1 (Visual refresh)

- `web/src/index.css` — new color variables + base styling
- `web/src/App.tsx` — header styling, state-dot animation class
- `web/src/components/*.tsx` — use new CSS variables, rounded corners, bar-style speaker labels

### Feature 2 (Keyword settings)

- `voice_chat/web/server.py` — add `GET /api/settings` and `POST /api/settings`
- `voice_chat/config.py` — add a `save_config(cfg, path)` helper for writing TOML back
- `web/src/components/SettingsModal.tsx` — new
- `web/src/App.tsx` — gear icon in header, modal toggle

### Feature 3 (Practice mode)

- `voice_chat/web/practice.py` — new, `WS /ws/practice` handler
- `voice_chat/web/server.py` — import + register the practice router
- `voice_chat/keyword_watcher.py` — expose `fuzzy_match_distance(text, phrase)` as a public helper (currently internal)
- `web/src/components/PracticePanel.tsx` — new
- `web/src/hooks/usePracticeSession.ts` — new, similar to useVoiceSession but pointed at /ws/practice

---

## Open questions for user review

1. **Color direction** — the "warm synthpop" palette above. Alternatives I considered:
   - **Paper dark** — deep charcoal with cream accents, very minimal (Notion-like)
   - **Terminal plus** — keep GitHub gray but add 1-2 warm accent pops
   - **Full retro synthwave** — more aggressive pink/cyan, grid patterns
   Which direction resonates? Or a different one entirely?

2. **Keyword save-and-restart** vs hot-reload — the plan above just saves to config.toml and asks the user to reconnect. Is that acceptable, or should we implement hot-reload (updates running KeywordWatcher without rejoining)?

3. **Practice mode scope** — just transcription + distance display, or should it also include audio playback (record your attempt and replay it so you can hear how your voice is being captured)?

4. **Settings scope** — just keywords for v1.1, or also expose model selection (opus vs sonnet), TTS voice, append_system_prompt_mode, etc.?

5. **Where the gear icon lives** — session header (current proposal), session picker page, or both?
