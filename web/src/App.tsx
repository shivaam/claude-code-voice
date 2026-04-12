import { useState, useEffect } from 'react'
import { Settings as SettingsIcon } from 'lucide-react'
import { ConversationLog } from './components/ConversationLog'
import { InputBar } from './components/InputBar'
import { SettingsModal } from './components/SettingsModal'
import { PracticePanel } from './components/PracticePanel'
import { useVoiceSession } from './hooks/useVoiceSession'
import type { SessionInfo } from './types'

function SessionPicker({ onSelect }: { onSelect: (id: string) => void }) {
  const [sessions, setSessions] = useState<SessionInfo[]>([])
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    fetch('/api/sessions')
      .then(r => r.json())
      .then(setSessions)
      .finally(() => setLoading(false))
  }, [])

  if (loading) return <div className="p-12 text-[var(--text-dim)] text-center">Loading sessions…</div>

  return (
    <div className="p-10 max-w-2xl mx-auto w-full">
      <div className="mb-8">
        <h1 className="text-3xl font-semibold tracking-tight text-[var(--text)]">voice-chat</h1>
        <p className="text-[var(--text-dim)] text-sm mt-2">Pick a Claude Code session to resume.</p>
      </div>
      <div className="space-y-2">
        {sessions.map(s => (
          <button
            key={s.uuid}
            onClick={() => onSelect(s.uuid)}
            className="w-full text-left p-4 rounded-lg border border-[var(--border)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] hover:bg-[color:var(--bg-elevated)] transition-colors"
          >
            <div className="text-xs font-mono text-[var(--text-dim)] tracking-wide">{s.uuid.slice(0, 8)}</div>
            <div className="text-sm mt-1.5 truncate text-[var(--text)]">{s.preview}</div>
          </button>
        ))}
      </div>
    </div>
  )
}

function VoiceSession({ sessionId, onBack }: { sessionId: string; onBack: () => void }) {
  const { state, entries, draft, error, sendText } = useVoiceSession(sessionId)
  const [showSettings, setShowSettings] = useState(false)
  const [showPractice, setShowPractice] = useState<{ commit: string; interrupt: string; fuzzy_max_edits: number } | null>(null)

  const stateClass =
    state === 'LISTENING' ? 'listening' :
    state === 'SENDING'   ? 'sending' :
    state === 'SPEAKING'  ? 'speaking' :
    'idle'

  return (
    <div className="flex flex-col h-screen">
      <header className="flex items-center justify-between px-5 py-3 border-b border-[var(--border)] bg-[var(--bg)]">
        <button
          onClick={onBack}
          className="text-[var(--text-dim)] hover:text-[var(--text)] text-sm transition-colors"
        >
          ← back
        </button>
        <div className="flex items-center gap-2.5">
          <span className={`state-dot ${stateClass}`} aria-hidden />
          <span className="text-xs uppercase tracking-wider text-[var(--text-dim)] font-medium">
            {state}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={() => setShowSettings(true)}
            className="text-[var(--text-dim)] hover:text-[var(--text)] p-1 rounded transition-colors"
            aria-label="settings"
          >
            <SettingsIcon size={16} />
          </button>
          <span className="text-xs font-mono text-[var(--text-dim)] px-2 py-1 rounded bg-[var(--bg-elevated)]">
            {sessionId.slice(0, 8)}
          </span>
        </div>
      </header>

      <ConversationLog entries={entries} draft={draft} />

      {error && (
        <div className="px-5 py-3 bg-[color:var(--state-error)]/10 border-t border-[var(--state-error)] text-[var(--state-error)] text-sm">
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
