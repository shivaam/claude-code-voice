import { useState, useEffect } from 'react'
import { ConversationLog } from './components/ConversationLog'
import { InputBar } from './components/InputBar'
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

  if (loading) return <div className="p-8 text-[var(--text-dim)]">Loading sessions...</div>

  return (
    <div className="p-8 max-w-2xl mx-auto">
      <h1 className="text-2xl font-bold mb-6">voice-chat</h1>
      <p className="text-[var(--text-dim)] mb-4">Pick a session to resume:</p>
      <div className="space-y-2">
        {sessions.map(s => (
          <button
            key={s.uuid}
            onClick={() => onSelect(s.uuid)}
            className="w-full text-left p-3 rounded border border-[var(--border)] hover:border-[var(--claude-color)] transition-colors"
          >
            <div className="text-sm font-mono text-[var(--text-dim)]">{s.uuid.slice(0, 8)}</div>
            <div className="text-sm mt-1 truncate">{s.preview}</div>
          </button>
        ))}
      </div>
    </div>
  )
}

function VoiceSession({ sessionId, onBack }: { sessionId: string; onBack: () => void }) {
  const { state, entries, draft, error, sendText } = useVoiceSession(sessionId)

  return (
    <div className="flex flex-col h-screen">
      <header className="flex items-center justify-between px-4 py-2 border-b border-[var(--border)]">
        <button onClick={onBack} className="text-[var(--text-dim)] hover:text-[var(--text)]">
          ← back
        </button>
        <div className="flex items-center gap-2">
          <span
            className="w-2 h-2 rounded-full"
            style={{
              backgroundColor:
                state === 'LISTENING' ? 'var(--user-color)' :
                state === 'SENDING' ? '#d29922' :
                state === 'SPEAKING' ? 'var(--claude-color)' :
                'var(--text-dim)',
            }}
          />
          <span className="text-sm text-[var(--text-dim)]">{state}</span>
        </div>
        <span className="text-xs font-mono text-[var(--text-dim)]">{sessionId.slice(0, 8)}</span>
      </header>

      <ConversationLog entries={entries} draft={draft} />

      {error && (
        <div className="px-4 py-2 bg-red-900/30 border-t border-[var(--error-color)] text-[var(--error-color)] text-sm">
          {error}
        </div>
      )}

      <InputBar state={state} onSend={sendText} />
    </div>
  )
}

export default function App() {
  const [sessionId, setSessionId] = useState<string | null>(null)
  if (!sessionId) return <SessionPicker onSelect={setSessionId} />
  return <VoiceSession sessionId={sessionId} onBack={() => setSessionId(null)} />
}
