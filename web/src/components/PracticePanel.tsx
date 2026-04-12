import { X, Check, Mic } from 'lucide-react'
import { usePracticeSession } from '../hooks/usePracticeSession'

interface Props {
  triggers: { commit: string; interrupt: string; fuzzy_max_edits: number }
  onClose: () => void
}

export function PracticePanel({ triggers, onClose }: Props) {
  const { ready, results, error } = usePracticeSession(triggers)

  return (
    <div
      className="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-4"
      onClick={onClose}
    >
      <div
        className="bg-[var(--bg-elevated)] border border-[var(--border)] rounded-xl w-full max-w-lg p-6 shadow-2xl max-h-[85vh] flex flex-col"
        onClick={e => e.stopPropagation()}
      >
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-semibold text-[var(--text)]">Practice keywords</h2>
          <button
            onClick={onClose}
            className="text-[var(--text-dim)] hover:text-[var(--text)] transition-colors"
            aria-label="close"
          >
            <X size={18} />
          </button>
        </div>

        <div className="text-sm text-[var(--text-dim)] mb-4">
          Say <span className="text-[var(--user-color)] font-medium">"{triggers.commit}"</span> or{' '}
          <span className="text-[var(--claude-color)] font-medium">"{triggers.interrupt}"</span> and
          see what Whisper heard.
          <br />
          Distance must be ≤ {triggers.fuzzy_max_edits} to match.
        </div>

        {error && (
          <div className="mb-4 text-sm text-[var(--state-error)]">{error}</div>
        )}

        {!ready && !error && (
          <div className="flex items-center gap-2 text-sm text-[var(--text-dim)] mb-4">
            <span className="state-dot idle" /> Loading STT model…
          </div>
        )}

        {ready && (
          <div className="flex items-center gap-2 text-sm text-[var(--user-color)] mb-4">
            <Mic size={14} />
            <span className="state-dot listening" />
            Listening — speak the phrase
          </div>
        )}

        <div className="flex-1 overflow-y-auto space-y-3 min-h-[100px]">
          {results.length === 0 && ready && (
            <div className="text-sm text-[var(--text-dim)] italic">
              No attempts yet. Try speaking the phrase.
            </div>
          )}
          {[...results].reverse().map(r => (
            <AttemptRow key={r.attempt} result={r} />
          ))}
        </div>

        <div className="flex justify-end pt-4">
          <button
            onClick={onClose}
            className="px-4 py-2 rounded-lg bg-[var(--bg)] border border-[var(--border)] text-sm text-[var(--text)] hover:border-[var(--accent)] transition-colors"
          >
            Done
          </button>
        </div>
      </div>
    </div>
  )
}

function AttemptRow({ result }: { result: { attempt: number; heard: string; commit: { distance: number; threshold: number; matched: boolean }; interrupt: { distance: number; threshold: number; matched: boolean } } }) {
  return (
    <div className="border border-[var(--border)] rounded-lg p-3 bg-[var(--bg)]">
      <div className="flex items-center justify-between mb-2">
        <span className="text-xs uppercase tracking-wider text-[var(--text-dim)]">
          Attempt {result.attempt}
        </span>
      </div>
      <div className="text-sm text-[var(--text)] mb-3 italic">
        "{result.heard || '(empty)'}"
      </div>
      <div className="space-y-1.5 text-xs">
        <DistanceRow
          label="Commit"
          color="var(--user-color)"
          distance={result.commit.distance}
          threshold={result.commit.threshold}
          matched={result.commit.matched}
        />
        <DistanceRow
          label="Interrupt"
          color="var(--claude-color)"
          distance={result.interrupt.distance}
          threshold={result.interrupt.threshold}
          matched={result.interrupt.matched}
        />
      </div>
    </div>
  )
}

function DistanceRow({
  label, color, distance, threshold, matched,
}: {
  label: string
  color: string
  distance: number
  threshold: number
  matched: boolean
}) {
  const displayDist = distance >= 999 ? '—' : String(distance)
  return (
    <div className="flex items-center justify-between">
      <span style={{ color }}>{label}</span>
      <span className="flex items-center gap-2">
        <span className="text-[var(--text-dim)] font-mono">
          distance {displayDist} / {threshold}
        </span>
        {matched ? (
          <span className="flex items-center gap-1 text-[var(--user-color)]">
            <Check size={12} /> match
          </span>
        ) : (
          <span className="text-[var(--text-dim)]">—</span>
        )}
      </span>
    </div>
  )
}
