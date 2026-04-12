import { useState, useEffect } from 'react'
import { Settings as SettingsIcon } from 'lucide-react'
import { ConversationLog } from './components/ConversationLog'
import { InputBar } from './components/InputBar'
import { SettingsModal } from './components/SettingsModal'
import { PracticePanel } from './components/PracticePanel'
import { useVoiceSession } from './hooks/useVoiceSession'
import type { SessionInfo } from './types'

function formatRelative(mtime: number): string {
  const now = Date.now() / 1000
  const delta = now - mtime
  if (delta < 60) return 'just now'
  if (delta < 3600) return `${Math.floor(delta / 60)}m ago`
  if (delta < 86400) return `${Math.floor(delta / 3600)}h ago`
  if (delta < 86400 * 7) return `${Math.floor(delta / 86400)}d ago`
  return new Date(mtime * 1000).toLocaleDateString()
}

function SessionPicker({ onSelect }: { onSelect: (id: string) => void }) {
  const [sessions, setSessions] = useState<SessionInfo[]>([])
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    fetch('/api/sessions')
      .then(r => r.json())
      .then(setSessions)
      .finally(() => setLoading(false))
  }, [])

  if (loading) {
    return (
      <div className="flex items-center justify-center h-screen text-sm text-[var(--text-dim)]">
        Loading…
      </div>
    )
  }

  return (
    <div className="max-w-3xl mx-auto w-full px-8 py-16">
      <h1 className="text-4xl font-semibold tracking-tight text-[var(--text)] mb-2">
        voice-chat
      </h1>
      <p className="text-[var(--text-dim)] text-sm mb-12">
        Resume a Claude Code session by voice.
      </p>

      <div className="space-y-1">
        {sessions.map(s => (
          <button
            key={s.uuid}
            onClick={() => onSelect(s.uuid)}
            className="group w-full text-left py-3 px-4 -mx-4 rounded-md hover:bg-[color-mix(in_srgb,var(--accent)_6%,transparent)] transition-colors"
          >
            <div className="flex items-baseline justify-between gap-4 mb-0.5">
              <span className="text-[11px] font-mono text-[var(--text-dim)] tracking-wide">
                {s.uuid.slice(0, 8)}
              </span>
              <span className="text-[11px] text-[var(--text-dim)] flex-shrink-0">
                {formatRelative(s.mtime)}
              </span>
            </div>
            <div className="text-[15px] text-[var(--text)] truncate leading-snug">
              {s.preview}
            </div>
          </button>
        ))}
      </div>
    </div>
  )
}

function VoiceSession({ sessionId, onBack }: { sessionId: string; onBack: () => void }) {
  const { state, entries, draft, error, sendText, pauseMic, resumeMic } = useVoiceSession(sessionId)
  const [showSettings, setShowSettings] = useState(false)
  const [showPractice, setShowPractice] = useState<{ commit: string; interrupt: string; fuzzy_max_edits: number } | null>(null)

  // Pause the main session's mic while practice is open to prevent
  // double-processing of the user's voice.
  useEffect(() => {
    if (showPractice) pauseMic()
    else resumeMic()
  }, [showPractice, pauseMic, resumeMic])

  const stateClass =
    state === 'LISTENING' ? 'listening' :
    state === 'SENDING'   ? 'sending' :
    state === 'SPEAKING'  ? 'speaking' :
    'idle'

  return (
    <div className="flex flex-col h-screen">
      <header className="flex items-center justify-between px-8 py-4">
        <button
          onClick={onBack}
          className="text-sm text-[var(--text-dim)] hover:text-[var(--text)] transition-colors"
        >
          ← back
        </button>
        <div className="flex items-center gap-2 text-xs text-[var(--text-dim)]">
          <span className={`state-dot ${stateClass}`} aria-hidden />
          <span className="tracking-wider uppercase">{state.toLowerCase()}</span>
        </div>
        <div className="flex items-center gap-3">
          <button
            onClick={() => setShowSettings(true)}
            className="text-[var(--text-dim)] hover:text-[var(--text)] transition-colors"
            aria-label="settings"
          >
            <SettingsIcon size={15} strokeWidth={1.75} />
          </button>
          <span className="text-[11px] font-mono text-[var(--text-dim)] tracking-wide">
            {sessionId.slice(0, 8)}
          </span>
        </div>
      </header>

      <ConversationLog entries={entries} draft={draft} />

      {error && (
        <div className="px-8 py-2 text-xs text-[var(--state-error)] border-t border-[color-mix(in_srgb,var(--state-error)_30%,transparent)]">
          {error}
        </div>
      )}

      <InputBar state={state} onSend={sendText} />

      {showSettings && (
        <SettingsModal
          onClose={() => setShowSettings(false)}
          onOpenPractice={(t) => {
            setShowSettings(false)
            setShowPractice(t)
          }}
        />
      )}
      {showPractice && (
        <PracticePanel
          triggers={showPractice}
          onClose={() => setShowPractice(null)}
        />
      )}
    </div>
  )
}

export default function App() {
  const [sessionId, setSessionId] = useState<string | null>(null)
  if (!sessionId) return <SessionPicker onSelect={setSessionId} />
  return <VoiceSession sessionId={sessionId} onBack={() => setSessionId(null)} />
}
