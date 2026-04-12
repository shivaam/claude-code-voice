import { useState, useEffect } from 'react'
import { X } from 'lucide-react'

interface Props {
  onClose: () => void
  onOpenPractice: (triggers: { commit: string; interrupt: string; fuzzy_max_edits: number }) => void
}

interface Triggers {
  commit: string
  interrupt: string
  fuzzy_max_edits: number
}

export function SettingsModal({ onClose, onOpenPractice }: Props) {
  const [triggers, setTriggers] = useState<Triggers | null>(null)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    fetch('/api/settings')
      .then(r => r.json())
      .then(data => setTriggers(data.triggers))
      .catch(() => setError('Failed to load settings'))
  }, [])

  // Close on Escape
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const handleSave = async () => {
    if (!triggers) return
    setSaving(true)
    setError(null)
    try {
      const res = await fetch('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ triggers }),
      })
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail || 'Save failed')
      }
      setSaved(true)
      setTimeout(() => setSaved(false), 2500)
    } catch (e: any) {
      setError(e.message || 'Save failed')
    } finally {
      setSaving(false)
    }
  }

  if (!triggers && !error) {
    return (
      <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50">
        <div className="text-[var(--text-dim)]">Loading settings…</div>
      </div>
    )
  }

  return (
    <div
      className="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-4"
      onClick={onClose}
    >
      <div
        className="bg-[var(--bg-elevated)] border border-[var(--border)] rounded-xl w-full max-w-md p-6 shadow-2xl"
        onClick={e => e.stopPropagation()}
      >
        <div className="flex items-center justify-between mb-5">
          <h2 className="text-lg font-semibold text-[var(--text)]">Settings</h2>
          <button
            onClick={onClose}
            className="text-[var(--text-dim)] hover:text-[var(--text)] transition-colors"
            aria-label="close"
          >
            <X size={18} />
          </button>
        </div>

        {error && (
          <div className="mb-4 text-sm text-[var(--state-error)]">{error}</div>
        )}

        {triggers && (
          <div className="space-y-5">
            <div>
              <label className="block text-xs uppercase tracking-wider text-[var(--text-dim)] mb-1.5">
                Commit phrase
              </label>
              <input
                type="text"
                value={triggers.commit}
                onChange={e => setTriggers({ ...triggers, commit: e.target.value })}
                className="w-full px-3 py-2 rounded-lg bg-[var(--bg)] border border-[var(--border)] focus:border-[var(--accent)] text-[var(--text)] outline-none transition-colors text-sm"
              />
              <p className="text-xs text-[var(--text-dim)] mt-1.5">Ends your turn. Claude sees the message and responds.</p>
            </div>

            <div>
              <label className="block text-xs uppercase tracking-wider text-[var(--text-dim)] mb-1.5">
                Interrupt phrase
              </label>
              <input
                type="text"
                value={triggers.interrupt}
                onChange={e => setTriggers({ ...triggers, interrupt: e.target.value })}
                className="w-full px-3 py-2 rounded-lg bg-[var(--bg)] border border-[var(--border)] focus:border-[var(--accent)] text-[var(--text)] outline-none transition-colors text-sm"
              />
              <p className="text-xs text-[var(--text-dim)] mt-1.5">Cuts Claude mid-response and takes you back to listening.</p>
            </div>

            <div>
              <label className="block text-xs uppercase tracking-wider text-[var(--text-dim)] mb-1.5">
                Fuzzy tolerance (0–10)
              </label>
              <input
                type="number"
                min={0}
                max={10}
                value={triggers.fuzzy_max_edits}
                onChange={e => setTriggers({ ...triggers, fuzzy_max_edits: parseInt(e.target.value, 10) || 0 })}
                className="w-24 px-3 py-2 rounded-lg bg-[var(--bg)] border border-[var(--border)] focus:border-[var(--accent)] text-[var(--text)] outline-none transition-colors text-sm"
              />
              <p className="text-xs text-[var(--text-dim)] mt-1.5">How forgiving the matcher is to mistranscription. Higher = more false positives.</p>
            </div>

            <div className="flex items-center justify-between pt-2">
              <button
                onClick={() => onOpenPractice(triggers)}
                className="text-sm text-[var(--accent)] hover:text-[var(--text)] transition-colors"
              >
                Practice keywords →
              </button>
              <div className="flex items-center gap-3">
                {saved && <span className="text-xs text-[var(--user-color)]">Saved. Reconnect to apply.</span>}
                <button
                  onClick={handleSave}
                  disabled={saving}
                  className="px-4 py-2 rounded-lg bg-[var(--accent)] text-[var(--bg)] text-sm font-medium hover:bg-[var(--claude-color)] disabled:opacity-50 transition-colors"
                >
                  {saving ? 'Saving…' : 'Save'}
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
