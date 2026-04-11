# voice-chat — ideas and future work

A running scratchpad of ideas, improvements, bug reports, and half-baked thoughts. Unlike the "Out-of-scope future work" section in the design spec (which is curated and stable), this file is the messy workbench — add freely, prune when something gets built or when it turns out to be a bad idea.

Organized by theme, not priority. When an idea graduates into real work, move it to `docs/superpowers/specs/` as a proper design doc.

---

## Barge-in and turn handling

- **Interrupt keyword false-positive suppression.** If Claude's TTS literally says the interrupt keyword (e.g. Claude says "happy to explain" and user's interrupt is "happy"), we fire a phantom barge-in. Fix: before speaking Claude's response, pre-scan it for the interrupt keyword; if found, either (a) temporarily disable interrupt detection for the duration of that specific response, or (b) replace the word in TTS input. Option (a) is less destructive.
- **Echo-rejection via text similarity.** During SPEAKING, we currently drop every non-interrupt segment as "probably echo". Smarter: compare the transcribed segment against the text Claude is currently speaking (word-level similarity via rapidfuzz). If >70% overlap, it's definitely echo — drop. If <30%, it's probably the user talking → trigger barge-in even without the keyword. Middle zone stays dropped conservatively.
- **Longer utterances mid-barge-in.** Right now `_barge_in` clears `transcript_buffer = []`. If the user says "happy and also can you explain X", we lose "and also can you explain X" because the whole segment is thrown out after the interrupt trigger fires. Should preserve the post-interrupt words as the start of the next turn.
- **Interrupt word configurability per environment.** If the user is reading a paper on happiness research, "happy" will false-trigger nonstop. Ideas: voice-activated phrase switching ("voice chat, use pineapple"), or per-topic config profiles loaded on session start.
- **Barge-in with no keyword (pure VAD-based interruption).** Watch for speech during SPEAKING; if duration > some threshold (e.g. 500 ms voiced) AND the transcript doesn't match what Claude is saying, barge in. Requires the text-similarity check from above.

## Transcription quality and latency

- **Initial prompt injection for Whisper.** Pass the trigger and interrupt phrases as `initial_prompt` to faster-whisper so it biases toward those words. Might help with mishears like "tigergo" vs "tiger go".
- **Per-user acoustic adaptation.** Collect a few minutes of the user's voice on first run, fine-tune Whisper's prompt biasing or eventually LoRA-adapt the model. Long-term idea.
- **Streaming TTS (Approach 2 from spec).** Upgrade `claude_runner` to use `--input-format stream-json --output-format stream-json --include-partial-messages` so TTS can start speaking while Claude is still generating. Eliminates the "silence while Claude thinks" gap on long responses. Biggest perceived latency win.
- **Persistent `claude` subprocess.** Instead of spawning a new `claude -p` per turn, keep one stream-json process alive for the whole voice-chat session. Saves 1-2s per turn on subprocess startup. Pairs naturally with streaming TTS.
- **Parallelize Whisper inference with VAD.** Right now a chunk waits for the previous chunk to finish transcribing. Chunks are independent — run them in parallel (multi-worker thread pool) so short utterances don't back up behind long ones.
- **Warm the model at startup.** Run a dummy inference on boot so the first real chunk isn't 1.5s slower than the rest.

## UX

- **Live waveform / VU meter in the UI.** Show mic input level so the user knows the mic is actually capturing. Would also make VAD debugging easier.
- **Conversation scrollback.** The deque holds 40 lines — can't see older turns. Let Ctrl+U / Ctrl+D scroll through history while voice-chat is running.
- **Inline error recovery.** When `claude` errors out, show the error but don't lose the user's in-flight transcript buffer — they shouldn't have to re-speak their whole turn.
- **Voice-activated meta commands.** "repeat that", "slower", "speed up", "switch to opus", "end session". Intercept in `ConversationLoop` before sending to Claude.
- **Save transcript as markdown.** End of session, dump the conversation to `~/.local/share/voice-chat/transcripts/<session-id>.md` for reading later.
- **Kokoro voice picker.** Kokoro ships many voices; a simple flag `voice-chat --voice af_bella` or an interactive picker at startup to try them.
- **State visible in prompt color or audible cue.** Subtle beep when state changes (e.g. low chime when Claude starts speaking, high chime when the tool is listening). Useful when you're not looking at the terminal.
- **Per-session notes.** Let the user say "note: this is the real question" and we save tagged notes alongside the session for review later.

## Architecture and reliability

- **Cross-project session resume: handle JSONL without `cwd` field.** Right now we fall back to `_decode_project_dir` which gets it wrong for directories with dashes in the name (e.g. `airflow-fork` → `/Users/me/airflow/fork`). Alternative: scan multiple messages in the JSONL looking for any one that has `cwd`, not just the first. Or use a directory-mapping file maintained by Claude Code itself if one exists.
- **Fork-session option wired through.** Config already has `claude.fork_on_start` but it's not plumbed through to the CLI flags. If true, pass `--fork-session` so voice-chat edits a copy of the session instead of mutating the original.
- **State machine visualization in logs.** On every transition, log the full (state, event, from, to) tuple so we can reconstruct the session timeline from logs alone.
- **Graceful recovery from `claude` subprocess crashes.** Right now we show an error and return to IDLE. We should check `claude --version` at startup and fail fast with a clear message if the CLI is missing or misconfigured, rather than waiting for the first turn to fail.
- **Pluggable STT / TTS backends behind protocols.** Already designed for this in the spec. Actually write the protocol classes so swapping Whisper → whisper.cpp or Kokoro → Piper is a one-liner.
- **Rich UI Live panels getting stacked.** Observed during `--verbose` runs: multiple `voice-chat` panel headers appeared, suggesting `rich.live.Live` is being re-initialized or the log handler is writing to stdout and colliding with the Live display. Investigate: make sure the file log handler isn't also echoing to stderr/stdout.
- **Mic device selection.** Right now we use default input. Add `--mic <device-name>` flag and `sd.query_devices()` listing.

## Features that would be genuinely new

- **Multi-speaker mode.** Two people in front of one mic; Whisper diarizes; Claude gets turn context like "Alice said X, Bob said Y, respond to Alice". Would need a diarization model (pyannote or similar).
- **Think-aloud mode.** User rambles through a problem; every 30 seconds Claude emits a short reflection ("so far you've said X; are you sure about Y?") without being asked. Requires Claude to run periodically instead of only on explicit turns.
- **Whisper confidence visualization.** Color words red/yellow/green in the live transcript based on Whisper's per-word confidence, so the user can see which words are unreliable before committing.
- **Voice cloning — make Claude sound like the user's tutor of choice.** Record a few minutes of someone they know, fine-tune a TTS voice. Emotional territory but technically feasible.
- **Conversation summarization at session end.** Ask Claude at the end: "summarize the key things we discussed in 5 bullet points"; save to `~/.local/share/voice-chat/summaries/`.

## Bugs and known limitations

- **Session JSONL without `cwd` field** — fallback path for old sessions is ambiguous. (See above.)
- **Directory names containing dashes** — `-Users-me-airflow-fork` can't be decoded unambiguously.
- **No Kokoro model auto-download** — user has to manually curl the ~337 MB of model + voices. Ideally we'd download on first run and show a progress bar.
- **Whisper first-run download is opaque** — the UI shows `state: IDLE` and the user thinks the tool is stuck, but actually faster-whisper is downloading 3 GB in the background. Should show download progress or block startup until model is cached.
- **PortAudio thread can't call `call_soon_threadsafe` after event loop is closing** — currently logged and ignored. Should be handled cleaner so Ctrl+C doesn't trigger warnings.
- **No Windows/Linux support yet** — macOS only.
