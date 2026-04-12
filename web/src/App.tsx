import { useState, useEffect } from 'react'
import { Settings as SettingsIcon } from 'lucide-react'
import { Button } from '@/components/ui/button'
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

  return (
    <div className="max-w-5xl mx-auto w-full px-10 py-20 flex-1 overflow-y-auto">
      <div className="mb-12">
        <h1 className="text-4xl font-semibold tracking-tight mb-2">voice-chat</h1>
        <p className="text-muted-foreground">Resume a Claude Code session by voice.</p>
      </div>

      {loading && <p className="text-muted-foreground text-sm">Loading sessions…</p>}

      {!loading && sessions.length === 0 && (
        <p className="text-muted-foreground text-sm">No sessions found under ~/.claude/projects/</p>
      )}

      <div className="space-y-0.5">
        {sessions.map(s => (
          <button
            key={s.uuid}
            onClick={() => onSelect(s.uuid)}
            className="group w-full text-left py-4 px-4 -mx-4 rounded-md hover:bg-accent transition-colors"
          >
            <div className="flex items-baseline justify-between gap-4 mb-1">
              <span className="text-[11px] font-mono text-muted-foreground tracking-wide">
                {s.uuid.slice(0, 8)}
              </span>
              <span className="text-[11px] text-muted-foreground tabular-nums flex-shrink-0">
                {formatRelative(s.mtime)}
              </span>
            </div>
            <div className="text-[15px] text-foreground truncate leading-snug">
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
      <header className="flex items-center justify-between px-6 py-3 border-b border-border/50">
        <Button variant="ghost" size="sm" onClick={onBack} className="gap-1.5 text-muted-foreground">
          <span className="text-base leading-none">←</span> back
        </Button>
        <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
          <span className={`state-dot ${stateClass}`} aria-hidden />
          <span className="tracking-wider uppercase">{state.toLowerCase()}</span>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="ghost"
            size="icon"
            onClick={() => setShowSettings(true)}
            className="text-muted-foreground"
            aria-label="settings"
          >
            <SettingsIcon size={15} strokeWidth={1.75} />
          </Button>
          <span className="text-[11px] font-mono text-muted-foreground tracking-wide px-2">
            {sessionId.slice(0, 8)}
          </span>
        </div>
      </header>

      <ConversationLog entries={entries} draft={draft} />

      {error && (
        <div className="px-6 py-2 text-xs text-destructive border-t border-destructive/30 bg-destructive/5">
          {error}
        </div>
      )}

      <InputBar state={state} onSend={sendText} />

      <SettingsModal
        open={showSettings}
        onOpenChange={setShowSettings}
        onOpenPractice={(t) => {
          setShowSettings(false)
          setShowPractice(t)
        }}
      />

      <PracticePanel
        triggers={showPractice}
        onOpenChange={(open) => { if (!open) setShowPractice(null) }}
      />
    </div>
  )
}

export default function App() {
  const [sessionId, setSessionId] = useState<string | null>(null)
  if (!sessionId) return <SessionPicker onSelect={setSessionId} />
  return <VoiceSession sessionId={sessionId} onBack={() => setSessionId(null)} />
}
