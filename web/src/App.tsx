import { useState, useEffect, useRef } from 'react'
import { Mic as MicIcon } from 'lucide-react'
import { Sidebar } from './components/Sidebar'
import { EmptyState } from './components/EmptyState'
import { ConversationLog } from './components/ConversationLog'
import { InputBar } from './components/InputBar'
import { SettingsModal } from './components/SettingsModal'
import { PracticePanel } from './components/PracticePanel'
import { useVoiceSession } from './hooks/useVoiceSession'

interface Triggers {
  commit: string
  interrupt: string
  fuzzy_max_edits: number
}

/** Live mic level meter. 5 bars light up proportional to smoothed peak.
 *  If all bars stay dark while the session expects input, the mic is muted
 *  or the wrong device is selected. */
function MicLevelMeter({ level, device }: { level: number; device: string }) {
  // Raw level is per-100ms peak of Float32 PCM — theoretical range [0, 1].
  // Chrome occasionally hands back values slightly above 1.0 due to AGC
  // overshoot; clamp so the UI doesn't read 200%.
  const clamped = Math.min(1, Math.max(0, level))

  // Exponential smoothing so transient noise clicks (keyboard, fan gusts)
  // don't strobe the meter. The ref keeps state across renders.
  const smoothedRef = useRef(0)
  const SMOOTH = 0.35 // lower = smoother
  smoothedRef.current = smoothedRef.current + SMOOTH * (clamped - smoothedRef.current)
  const smoothed = smoothedRef.current

  // Log-ish scale for bars so soft speech shows some bars.
  const scaled = Math.min(1, Math.sqrt(Math.min(1, smoothed * 5)))
  const bars = 5
  const lit = Math.round(scaled * bars)
  const silent = smoothed < 0.005

  return (
    <div
      className={`flex items-center gap-1.5 rounded-full border border-border-soft bg-background/60 px-2.5 py-1 text-[10px] ${silent ? 'text-muted-foreground/70' : 'text-foreground'}`}
      title={device ? `Input: ${device}${silent ? ' — receiving silence' : ''}` : undefined}
    >
      <div className="flex items-end gap-[2px]">
        {Array.from({ length: bars }).map((_, i) => (
          <span
            key={i}
            className="w-[3px] rounded-sm transition-colors"
            style={{
              height: `${6 + i * 2}px`,
              background: i < lit
                ? (i < 2 ? 'var(--user)' : i < 4 ? 'var(--primary)' : 'var(--claude)')
                : 'var(--border)',
            }}
          />
        ))}
      </div>
      <span className="font-mono tabular-nums">
        {silent ? 'silent' : `${Math.round(smoothed * 100)}%`}
      </span>
    </div>
  )
}

/**
 * The live session pane. Remounted when sessionId changes so the hook's
 * WebSocket + audio graph are torn down and rebuilt cleanly between sessions.
 */
function SessionPane({ sessionId }: { sessionId: string }) {
  const {
    state, entries, draft, error, sendText, pauseMic, resumeMic,
    micArmed, micError, startListening, isConnected,
    micLevel, micDevice,
  } = useVoiceSession(sessionId)
  const [practiceOpen, setPracticeOpen] = useState<Triggers | null>(null)

  useEffect(() => {
    if (practiceOpen) pauseMic()
    else resumeMic()
  }, [practiceOpen, pauseMic, resumeMic])

  const stateClass =
    state === 'LISTENING' ? 'listening' :
    state === 'SENDING'   ? 'sending' :
    state === 'SPEAKING'  ? 'speaking' :
    'idle'

  // Vivid state pill: each state gets its own tinted background/text so it
  // reads at a glance from across the room. "Idle" stays muted by design —
  // it's the resting state and shouldn't compete for attention.
  const statePillClass =
    state === 'LISTENING'
      ? 'border-[color:var(--state-listen)]/40 bg-[color:var(--state-listen)]/15 text-[color:var(--state-listen)]'
    : state === 'SENDING'
      ? 'border-[color:var(--state-send)]/40 bg-[color:var(--state-send)]/15 text-[color:var(--state-send)]'
    : state === 'SPEAKING'
      ? 'border-[color:var(--state-speak)]/40 bg-[color:var(--state-speak)]/15 text-[color:var(--state-speak)]'
    : 'border-primary/25 bg-primary/8 text-primary/90'

  const stateLabel = state.toLowerCase()

  return (
    <div className="flex h-full flex-col">
      {/* In-session header: context for the active conversation */}
      <header className="sticky top-0 z-10 flex items-center justify-between border-b border-border bg-panel/85 px-6 py-3 backdrop-blur-xl">
        <div className="flex items-baseline gap-3">
          <span className="font-display text-[15px] italic tracking-tight">Active session</span>
          <span className="font-mono text-[10.5px] tracking-[0.08em] text-muted-foreground">
            {sessionId.slice(0, 8)}
          </span>
        </div>
        <div className="flex items-center gap-2">
          {micArmed && (
            <MicLevelMeter level={micLevel} device={micDevice} />
          )}
          <div className={`flex items-center gap-2 rounded-full border px-2.5 py-1 text-[10.5px] font-semibold uppercase tracking-[0.14em] transition-colors ${statePillClass}`}>
            <span className={`state-dot ${stateClass}`} aria-hidden />
            <span>{stateLabel}</span>
          </div>
        </div>
      </header>

      {/* Conversation log. Must be a flex-column so ScrollArea's flex-1
          min-h-0 inside ConversationLog actually constrains — otherwise
          long messages grow past the viewport and nothing scrolls. */}
      <div className="relative flex flex-col flex-1 min-h-0 overflow-hidden bg-panel">
        <ConversationLog entries={entries} draft={draft} />

        {/* Start-listening overlay. Modern browsers require an explicit
            user gesture before getUserMedia, so we always gate mic access
            behind a clear button (also better UX — no silent mic-on). */}
        {!micArmed && (
          <div className="pointer-events-none absolute inset-0 flex items-end justify-center pb-10">
            <button
              onClick={startListening}
              disabled={!isConnected}
              className="pointer-events-auto group flex items-center gap-3 rounded-full border border-primary/40 bg-card/95 px-5 py-2.5 text-[13px] font-medium text-foreground shadow-lg backdrop-blur transition-all hover:border-primary hover:bg-primary hover:text-primary-foreground disabled:opacity-50"
            >
              <span className="flex h-7 w-7 items-center justify-center rounded-full bg-primary/15 text-primary transition-colors group-hover:bg-primary-foreground/15 group-hover:text-primary-foreground">
                <MicIcon size={14} strokeWidth={2} />
              </span>
              <span>{isConnected ? 'Start listening' : 'Connecting…'}</span>
            </button>
          </div>
        )}
      </div>

      {micError && (
        <div className="border-t border-destructive/30 bg-destructive/10 px-6 py-2 text-xs text-destructive">
          {micError}
        </div>
      )}

      {error && (
        <div className="border-t border-destructive/30 bg-destructive/5 px-6 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      {/* Composer */}
      <div className="border-t border-border bg-sidebar/40">
        <InputBar state={state} onSend={sendText} />
      </div>

      <PracticePanel
        triggers={practiceOpen}
        onOpenChange={(open) => { if (!open) setPracticeOpen(null) }}
      />
    </div>
  )
}

export default function App() {
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [showSettings, setShowSettings] = useState(false)
  const [practiceFromSettings, setPracticeFromSettings] = useState<Triggers | null>(null)

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar
        activeSessionId={sessionId}
        onSelect={setSessionId}
        onOpenSettings={() => setShowSettings(true)}
      />

      <main className="flex h-full min-w-0 flex-1 flex-col bg-panel">
        {sessionId ? (
          <SessionPane key={sessionId} sessionId={sessionId} />
        ) : (
          <EmptyState />
        )}
      </main>

      <SettingsModal
        open={showSettings}
        onOpenChange={setShowSettings}
        onOpenPractice={(t) => {
          setShowSettings(false)
          setPracticeFromSettings(t)
        }}
      />

      {/* Practice launched from sidebar (outside any session) */}
      <PracticePanel
        triggers={practiceFromSettings}
        onOpenChange={(open) => { if (!open) setPracticeFromSettings(null) }}
      />
    </div>
  )
}
