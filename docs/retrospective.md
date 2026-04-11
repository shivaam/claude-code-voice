# voice-chat — Retrospective & v2 Thinking

**Date:** 2026-04-11
**Context:** One-day build session. Spec → plan → ~15 module implementation → multiple rounds of real-use debugging. This doc is the honest post-mortem: what we built, what broke, what we learned, and how we'd build it differently if starting fresh.

Not a marketing doc. Lessons only matter if we're blunt about what went wrong.

---

## 1. What we built

A single-process Python tool that wraps `claude -p --resume <uuid>` in a voice interface so the user can speak to an existing Claude Code conversation instead of typing. Core loop:

```
mic → silero-VAD → faster-whisper or mlx-whisper → keyword watcher
                                                         ↓
                                          (tiger go) → claude subprocess → response
                                                         ↓
                                          parse markdown → extract code blocks
                                                         ↓
                                          Kokoro TTS → speakers
```

11 modules, ~2000 lines, 52 passing tests, one swappable STT backend (faster-whisper CPU vs mlx-whisper GPU), fire-and-forget TTS for real barge-in, wall-clock echo rejection, hallucination filter, cross-project session resume, previous-turn context on resume.

**What it does well in practice** (as of the final working version):
- Resumes any Claude Code session from anywhere on disk
- Socratic-paced conversation with arbitrary thinking pauses
- Kokoro TTS sounds natural (not `say`-mechanical)
- mlx-whisper hits ~4-6× realtime on M3 Pro
- Stripping code blocks from narration means TTS doesn't read code aloud

**What it still doesn't do:**
- Streaming TTS (we wait for full Claude response)
- Instant barge-in (100-500ms delay because interrupt detection is in the transcription pipeline)
- Progress visibility during model downloads
- Transcript export
- Configurable system prompt per session
- Linux or Windows

---

## 2. Bugs, grouped by root cause

### 2.1 "I didn't verify the model / library API before committing"

**The single most recurring failure mode of the session.**

- **Wrong MLX model name** (`whisper-medium.en-mlx-q4`). Agent guessed at the suffix without checking HF. Every transcription 401'd. User stared at "waiting for speech" for several minutes.
  - *Real suffix:* `-4bit` / `-8bit`
  - *How I found it:* after the fact, with `curl -s -o /dev/null -w "%{http_code}"` against 13 candidate names
- **mlx-whisper doesn't accept `beam_size`** — even `beam_size=1` (greedy). Code passed it "for safety" → mlx raised `Beam search decoder is not yet implemented`.
  - *Real fix:* omit the param entirely; mlx defaults to greedy
- **`cpu_threads=os.cpu_count()` on M3 Pro hurt throughput** — the M3 Pro has 5 P-cores + 6 E-cores. Scheduling CTranslate2 across 11 threads caused work-stealing between asymmetric cores.
  - *Real fix:* `sysctl hw.perflevel0.logicalcpu` → 5

**Root lesson:** when we say "add backend X", we need a verification step that actually calls the API we claim to use, with a non-trivial input, before anything gets committed. A subagent can ship broken code confidently if nobody checks.

### 2.2 "Fuzzy matching on short single-word keywords"

Started with `interrupt = "happy"` (5 letters). Whisper transcribed `"your hips rotate"`; `hips` is Levenshtein-3 from `happy`; our `max_edits=3` matched it; interrupt fired mid-response → TTS cut off unexpectedly.

**The math:** Levenshtein distance ≤ 3 from a 5-letter word captures a huge fraction of common English 4-5 letter words. `hay`, `hips`, `hope`, `help`, `halt`, `harry`, `happen`, `hippy`, `hoppy`, `hippie`. Single-word fuzzy matching is fundamentally unworkable.

**Lesson:** multi-word trigger phrases get exponentially harder to false-match (P_false ≈ P_word^N). Default to 2-word triggers. `"stop tiger"` survived 8 adversarial test cases including `"happy birthday to you"`.

### 2.3 "Priority-by-order instead of best-match"

Original `check()` checked interrupt first, fell through to commit. When the user said `"tiger go"`:
- commit distance = 0 (exact)
- interrupt (`"tiger stop"`) distance = 3 (fuzzy within threshold)
- first check = interrupt → matched
- commit was never tried

Four rounds of "it's not working" before we found it in the logs. **The fix was 10 lines. The time to find the bug was ~40 minutes** because we tried three irrelevant things first (bigger max_edits, different phrases, more tolerance).

**Lesson:** when two fuzzy paths can match the same input, never use positional priority. Always compute all candidates and pick the closest.

### 2.4 "Silent error swallowing"

Two instances:

1. `transcriber_mlx.run()` caught every exception with `log.warning("transcription failed: %s"); continue`. When the model repo was wrong, it 401'd on every chunk forever. From the user's perspective: tool "stuck on IDLE" with no indication anything was wrong. From the log: ~200 identical 401s scrolling by.

2. `_warm_model` caught its own exception with `log.warning(...)` and returned normally. So model-load failures at startup were demoted to a log line and the tool continued with a broken model.

**Fix:** Failures should propagate by default. Only swallow exceptions when the alternative is worse. Add a consecutive-failure counter for paths where retry is actually wanted. Make warmup failures loud and fatal.

**Lesson:** "graceful degradation" is a euphemism for "invisible failure". If a subsystem can't do its job, the user should know.

### 2.5 "Grace period instead of actual causal tracking"

The echo-feedback problem had three attempted fixes, each subtler:

1. **v1 (bad): Mute the mic during SPEAKING.** Worked but killed barge-in, which was the whole point of the earlier barge-in refactor.
2. **v2 (wrong mental model): Mute = bad, drop segments during SPEAKING via state check.** Better, but raced. Audio captured at T=4 during SPEAKING might be transcribed at T=6 (state now IDLE) and arrive on the queue during IDLE — contaminating the next turn.
3. **v2b (adhoc): Add a 1-second `await asyncio.sleep()` grace period before transitioning IDLE.** Worked for short Claude responses but failed on long responses where MLX transcription latency exceeded 1 second.
4. **v3 (actual fix): Wall-clock `captured_at` on every AudioChunk, propagated through TranscribedSegment, compared against `tts_ended_at` in the main loop.** Watertight regardless of transcription latency. Independent of state.

**Root cause of the flailing:** we kept trying to fix the problem using *time since state change* when the actually-correct signal was *time of audio capture*. **The whole time, the answer was to track the causal fact we cared about, not approximate it with a sleep.**

**Lesson:** when you find yourself tuning a constant (`sleep(1.0)` → `sleep(1.5)` → `sleep(2.0)`), you've misframed the problem. The right fix is a different primitive, not a bigger number.

### 2.6 "Whisper hallucinations on quiet audio"

Whisper's well-known failure mode: feed it ambiguous quiet audio, it hallucinates a long string of filler words (`you you you ... `, `Thank you. Thank you. ...`). These were getting captured during SPEAKING (from faint mic feedback) and contaminating the transcript.

**Fix:** `is_hallucination(text)` in `state.py` — filters segments where unique-word ratio is below 0.3 for 6+ word utterances. Unit tested with 5 cases.

**Lesson:** known model failure modes should have explicit filters, not be hoped away. Whisper hallucinations are documented and predictable — we should have added the filter from day one.

### 2.7 "Blocking `await tts_task` kills concurrent barge-in"

Original `_handle_commit` did `tts_task = asyncio.create_task(tts.speak(...)); await tts_task`. The await blocked the main loop from consuming segments during SPEAKING → barge-in couldn't ever fire → we worked around it with mic muting.

The refactor to fire-and-forget was the right architectural move, but **we built mic-muting first because we didn't recognize the architectural mistake.** We built a workaround that hid the structural bug for days.

**Lesson:** when you're building a workaround for something the architecture should handle natively, stop and fix the architecture first. The time savings are almost always illusory.

### 2.8 "Cross-project session resume"

Claude Code scopes sessions by project (derived from cwd). The session UUID d169af53 was created when `claude -p` was invoked from `~/workspace/airflow` → stored under `~/.claude/projects/-Users-randomblueberries-workspace-airflow/`. When voice-chat tried to resume from `~/workspace/voice-chat`, the `claude` CLI looked in its own project dir and 404'd.

**Fix:** `SessionManager` now reads the `cwd` field from the JSONL on first line scan, returns a `ResolvedSession(uuid, cwd)`, and `ClaudeRunner` spawns the subprocess with `cwd=resolved.cwd`.

**Lesson:** third-party tools have hidden scope rules. When a session-based resume feature is on the hot path, test it cross-directory from day one. We didn't — we created session in one dir and tested from the same dir. Took real user to hit the bug.

### 2.9 UI / terminal rendering bugs (not fully fixed)

During `--verbose` runs, the rich `Live` panel sometimes got duplicated or "stacked" in the terminal. Suspected cause: log output also goes to stdout (via a handler we didn't explicitly disable) and collides with the Live renderer.

**Status:** still open. Needs investigation into logging handler config vs rich's stdout ownership.

---

## 3. What actually worked well

Worth naming the decisions that held up under real use:

- **Subprocess per turn for Claude.** Simple, robust, uses subscription auth, cross-project via cwd. Each turn is an isolated failure unit. `claude -p --output-format json` is a clean interface.
- **Eleven focused modules with narrow interfaces.** Swapping faster-whisper for mlx-whisper was ~80 lines in one new file plus 10 lines in main.py. Modularity paid off directly.
- **Protocol-shaped swappability.** We designed `Transcriber` as a duck-typed class, not a real `typing.Protocol`, but the interface was tight enough that a subagent could produce a drop-in replacement without touching the main module.
- **Hallucination filter as a shared utility in `state.py`.** Single source of truth, both transcriber backends use it.
- **`claude_runner.py` as the only subprocess-aware module.** Everything else is ignorant. Mockable with `patch("asyncio.create_subprocess_exec")` in tests.
- **TOML config merging over defaults.** Adding new keys (`backend`, `mlx_model`) was a 2-line change in `config.py` and zero in the user's existing config file.
- **The keyword detection abstraction.** Separating "check tail for commit" from "check anywhere for interrupt" turned out to be exactly the right split (in hindsight).
- **Committing frequently with clear messages.** 20+ commits over the session made it trivial to understand the evolution and revert individual fixes if needed.
- **Running tests after every change.** 47 → 52 tests, always green, caught regressions instantly.

---

## 4. What we'd build differently in v2

### 4.1 Architecture: event bus + explicit state machine

The current state machine is a hand-rolled enum with transition logic scattered across `main.py`. Two problems:

1. State transitions happen under `self.conv.lock` in the main loop, but `_run_claude_and_tts` mutates state without acquiring the lock. Technically racy.
2. Transitions have no centralized log of "what happened when". Debugging races is hard.

**Proposed v2:** use `python-statemachine` or similar, with explicit events:

```python
class ConversationMachine(StateMachine):
    idle = State("idle", initial=True)
    listening = State("listening")
    sending = State("sending")
    speaking = State("speaking")

    user_started_speaking = idle.to(listening)
    commit_triggered = listening.to(sending)
    claude_returned = sending.to(speaking)
    tts_finished = speaking.to(idle)
    interrupt_triggered = speaking.to(listening) | sending.to(listening)
    error = sending.to(idle) | speaking.to(idle)
```

Benefits: impossible transitions become compile-time errors, transition history is automatic, testability is dramatic.

### 4.2 Audio source abstraction

`AudioCapture` is hardcoded to `sounddevice.InputStream`. Would love to:

- Test with pre-recorded WAVs (real integration tests)
- Support file input (transcribe a saved call)
- Support remote mic over network

Turn `AudioCapture` into a concrete implementation of an `AudioSource` protocol:

```python
class AudioSource(Protocol):
    async def chunks(self) -> AsyncIterator[AudioChunk]: ...
    def mute(self) -> None: ...
    def unmute(self) -> None: ...
```

Then `MicAudioSource`, `WavFileAudioSource`, `MockAudioSource` as implementations.

### 4.3 Proper async pipeline, not nested `run_in_executor`

The current pipeline is a chain of asyncio Queues with thread-pool callbacks:

```
PortAudio thread → queue → Transcriber.run (awaits) → run_in_executor (blocking) → queue → ConversationLoop
```

This works but debugging is hard and inference runs serialize on a single CPU pool. In v2 I'd split into:

- A dedicated `TranscriptionPipeline` class with its own worker pool, exposing `await pipeline.submit(chunk) -> TranscribedSegment`
- `BargeinDetector` as a separate async task that taps the transcript stream and fires events on the bus
- `ConversationLoop` purely drives the state machine, no direct knowledge of audio

This also enables **parallel transcription** — two chunks processed concurrently on separate GPU streams (currently we serialize).

### 4.4 Wall-clock + stream-clock everywhere

Right now we have:

- `TranscribedSegment.start` / `end` — cumulative stream clock (seconds of audio processed). Unused.
- `TranscribedSegment.captured_at` — wall clock. Added as an afterthought for the echo fix.

In v2, every chunk carries both from day one, plus `transcribed_at` so we can instrument the full pipeline's latency from capture to availability.

### 4.5 Integration test harness

The current test suite is all unit tests. No end-to-end test. The entire echo + hallucination + barge-in + model-name-wrong series of bugs would have been caught by a real integration test:

```python
async def test_conversation_loop_rejects_echo_during_speaking():
    # Fake chunks: 3 captured during SPEAKING + 1 captured after
    mic = MockAudioSource(chunks=[
        AudioChunk(pcm=..., captured_at=1.0),  # during SPEAKING
        AudioChunk(pcm=..., captured_at=2.0),  # during SPEAKING
        AudioChunk(pcm=..., captured_at=5.0),  # after TTS ended (t=4.5)
    ])
    claude = MockClaude(response="hello world")
    tts = MockTTS(duration=3.5)  # TTS ends at tts_ended_at=4.5

    loop = ConversationLoop(audio_source=mic, claude=claude, tts=tts, ...)
    await loop.run_one_turn()

    # The user's next turn should contain only the chunk captured at t=5.0
    assert loop.last_user_turn == ["chunk_at_5.0"]
```

This is maybe 200 lines of fakes and 5-10 integration tests. It would have saved us hours.

### 4.6 Startup progress UI

Users see "voice-chat ready" then nothing while the model downloads (possibly 400 MB over a slow connection). We should show:

- `silero-vad: loaded`
- `whisper: downloading... 42% (168/400 MB)`
- `kokoro: checking cache`
- `claude cli: verified`

Each as a spinner line in the terminal BEFORE the main UI comes up. rich makes this trivial.

### 4.7 Graceful shutdown

Current Ctrl+C handling leaves threads dangling and prints stack traces in the terminal. In v2, `async_main` should install signal handlers that cleanly cancel all running tasks in a deterministic order:

```python
1. audio_capture.stop()       # stop producing new chunks
2. await transcriber.drain()  # finish any in-flight inference
3. await tts_task if not done # or cancel it
4. ui.stop()                  # restore terminal
5. exit code
```

### 4.8 Structured logging with event codes

Current logs are free-form strings with `[prefix]`. Hard to grep reliably, hard to post-process. In v2:

```python
log.info("event", code="TTS_ENDED", session=uuid, tts_ended_at=..., duration_s=...)
```

And a log analysis script that can answer questions like "what's my average transcription latency over the last 20 turns".

### 4.9 Metrics and telemetry

Capture per-turn:
- Time from `tiger go` to claude subprocess spawn
- Time from subprocess spawn to first response byte
- Response text length, tokens
- TTS synthesis time, playback time
- Transcription latency per chunk
- Cumulative session cost

Write to a rolling file. Used both for the user (UI panel showing session stats) and for tuning (which Whisper model / Kokoro voice / Claude model works best).

---

## 5. Features to build next, in priority order

1. **Streaming TTS (Approach 2).** The biggest perceived-latency win. Right now you wait for full Claude response before hearing anything. With `--input-format stream-json --output-format stream-json`, we can start TTS on the first sentence while Claude is still generating. Cuts end-to-end latency by 50-70% on long responses.

2. **Persistent `claude` subprocess.** Tied to #1. One long-lived process with stream-json IPC instead of spawning per turn. Saves 1-2s per turn, eliminates cold-cache prompt reload.

3. **Voice-activated meta commands.** "Repeat that", "slower", "switch to sonnet", "end session", "save transcript". These should be handled in the main loop, not forwarded to Claude. Needs a secondary keyword matcher layer.

4. **Transcript export on exit.** Dump the whole session to `~/.local/share/voice-chat/transcripts/<uuid>.md`. Markdown with code block fences preserved.

5. **Per-session configurable system prompt.** Different learning modes: Socratic, explainer, debate partner, interview prep. Stored in config profiles you switch with a CLI arg.

6. **Startup progress UI.** Model download/load progress visible.

7. **Kokoro voice picker.** Preview voices, save choice. Kokoro has ~10+ voices and default `af_bella` isn't necessarily the best for everyone.

8. **Conversation metadata panel.** Session duration, turn count, token budget remaining, avg latency. Displayed as a footer in the rich UI.

9. **Linux support.** Non-trivial (PortAudio + Kokoro + silero on Linux need validation) but the target hardware exists for many users.

10. **Per-word confidence coloring** in the live transcript. Visualize which words Whisper was unsure about.

---

## 6. Process lessons (meta, not technical)

### 6.1 Subagents can ship broken code confidently

The mlx-whisper backend was built by a background agent. It compiled. Tests passed. The agent's report claimed verification ("imports cleanly", "instantiates cleanly"). But the agent hadn't **actually run a transcription** on the real hardware — just `import mlx_whisper` and instantiation. The first real inference revealed two bugs: wrong model name AND beam_size.

**Lesson:** subagent tasks should include "verify with real input, not just imports" as an explicit checklist item. Better: the parent should run a smoke test itself before considering the agent's work done.

### 6.2 Logs beat hypotheses every time

Round 1 of the "tiger go doesn't work" bug involved three wrong hypotheses (Whisper mishearing, no_speech_threshold, merge-into-one-word) over ~30 minutes. Then I added the `[keyword] check: tail=X dist_to_commit=0 dist_to_interrupt=3` log line and the root cause was visible in the first run: priority was inverted.

**Lesson:** debug logs at event boundaries should exist from day one, not be added reactively. Especially for fuzzy-matching paths where a bad decision is hard to spot in code review.

### 6.3 Real use finds everything; synthetic benchmarks find nothing

My benchmark for "is Whisper fast enough?" used a multi-frequency sine sweep as fake speech. It concluded Whisper was unusably slow (0.3× realtime). In real use, Whisper on real speech was 2-5× faster. The sine sweep caused massive token hallucination in the decoder, bloating inference time.

**Lesson:** never benchmark ML models on synthetic audio. Always use a small real-speech fixture, even if you have to record it yourself.

### 6.4 Commit messages as post-mortem material

Our commit messages explained the bug, the fix, and the reasoning. Re-reading them during this retrospective felt like reading a series of small incident reports. That quality of commit message is expensive to write but cheap to benefit from later.

### 6.5 When the user reports a bug, read the log first

Several times I jumped to "here's a fix" before looking at the log. The log had the answer. Discipline: when the user says "X doesn't work", the first response is `tail -100 ~/.local/share/voice-chat/voice-chat.log | grep ...`, not a code edit.

### 6.6 Workarounds are debt

Mic muting was a workaround for the real bug (TTS blocking the main loop). Shipping the workaround delayed finding the root cause by at least 2 rounds. The workaround-masking-bug pattern is seductive because it makes the symptom go away.

**Red flag:** any time the fix is "add a flag to skip this path", consider whether the path shouldn't be there at all.

---

## 7. Open questions for v2

1. **Should Whisper mode be streaming or chunked?** Current: chunked (silero-VAD → whole chunk → one transcribe call). Streaming (token-by-token output as audio streams in) would enable faster per-turn UI feedback but complicates the pipeline.

2. **Should barge-in use KWS (keyword-spotter) instead of full Whisper?** openWakeWord or Porcupine runs a tiny always-on model that detects a specific phrase in ~20ms with <1% CPU. Way lower latency than waiting for Whisper to emit a segment. Tradeoff: only detects the exact phrase you trained on.

3. **Should the state machine run in a different process?** Current: all in one Python process. In v2 we could split into an audio daemon + a UI/orchestrator. Pros: crash isolation, remote mic. Cons: IPC complexity.

4. **Should we support multi-user / diarization?** Technically achievable with pyannote. UX-wise: way more complicated. Might be worth it for pair-learning scenarios.

5. **Should we add emotional/prosodic features?** Kokoro supports rate/pitch. Using them to vary Claude's voice based on "this is a question" vs "this is an explanation" might feel more natural. Or it might feel cartoonish.

---

## 8. What we learned about the tool's *purpose*

Started thinking voice-chat was a convenience tool — type less, read less. Ended up finding it's actually a **pace-change tool**. The real value isn't audio I/O; it's that **voice forces a slower, more deliberate mode of engagement with Claude** that the text UI doesn't.

- Typing rewards efficiency. You compress your thought into the minimum viable prompt.
- Speaking rewards elaboration. You find yourself explaining your reasoning to Claude as you go.

Claude Opus + Socratic prompt + voice + room to think feels measurably different from Claude Opus + text + "help me think". The voice loop creates psychological space for thinking out loud in a way that text doesn't.

If that's the real value, it changes some priorities:
- Deep, patient Opus responses > fast Sonnet responses (already done)
- Comfortable long pauses > quick turnaround (already done)
- Prosodic/natural TTS > robotic `say` (already done)
- Being able to mumble, retry, interrupt yourself > committing crisp turns
- Conversation resumption to continue trains of thought > one-off queries

v2 should lean further into the "pace-change" framing instead of drifting toward "another chat UI". That's the north star.

---

## 9. Status

- [x] Working on macOS arm64, M3 Pro, Claude Pro subscription
- [x] Both STT backends selectable via config
- [x] Kokoro TTS default, `say` fallback
- [x] Echo rejection watertight via wall-clock timestamps
- [x] Robust interrupt keyword
- [x] Cross-project session resume
- [ ] UI rendering bugs with `--verbose` still open
- [ ] No streaming TTS (Approach 2 pending)
- [ ] No voice meta-commands
- [ ] No integration test harness
- [ ] No metrics / telemetry
- [ ] No Linux / Windows

---

## 10. If I were starting over tomorrow

I'd structure the first week as:

**Day 1:** Spec + plan (already good). ~1hr talking + 1hr writing.
**Day 2:** Integration test harness first. Fake mic, fake claude, fake TTS. Build the state machine against tests. ~4hrs.
**Day 3:** Real `AudioSource` + `Transcriber` implementations. Use real small fixtures for Whisper verification from the start. ~4hrs.
**Day 4:** Claude subprocess + session manager. Test cross-project from day one. ~3hrs.
**Day 5:** Wire + TTS + end-to-end manual test. ~3hrs.
**Day 6:** Debug real usage. Fix bugs with logs, not hypotheses. ~4hrs.
**Day 7:** MLX backend swap + streaming TTS. ~4hrs.

The big change vs how it actually went: **integration tests first**, not after. Every bug we hit in the session would have been caught by a handful of tests running against fakes, and the cost of those tests is much less than the cost of finding the bug live.

Second biggest change: **verify any claimed library API with a real call before committing code that assumes it works**. The mlx-whisper bug cost us 45 minutes of "why is nothing transcribing" because nobody had actually run a real transcription call on the real hardware.
