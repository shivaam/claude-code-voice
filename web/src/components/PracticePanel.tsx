import { Check, Mic } from 'lucide-react'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from '@/components/ui/dialog'
import { ScrollArea } from '@/components/ui/scroll-area'
import { usePracticeSession, type PracticeResult } from '../hooks/usePracticeSession'

interface Props {
  triggers: { commit: string; interrupt: string; fuzzy_max_edits: number } | null
  onOpenChange: (open: boolean) => void
}

export function PracticePanel({ triggers, onOpenChange }: Props) {
  const { ready, results, error } = usePracticeSession(triggers)

  return (
    <Dialog open={triggers !== null} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Practice keywords</DialogTitle>
          <DialogDescription>
            Say the commit or interrupt phrase and see exactly what Whisper heard
            and whether the fuzzy matcher would fire.
          </DialogDescription>
        </DialogHeader>

        {triggers && (
          <>
            <div className="text-sm text-muted-foreground">
              Commit: <span className="text-[color:var(--user)] font-medium">"{triggers.commit}"</span>
              {' · '}
              Interrupt: <span className="text-[color:var(--claude)] font-medium">"{triggers.interrupt}"</span>
              {' · '}
              Threshold: {triggers.fuzzy_max_edits}
            </div>

            {error && <p className="text-sm text-destructive">{error}</p>}

            {!ready && !error && (
              <div className="flex items-center gap-2 text-sm text-muted-foreground">
                <span className="state-dot idle" /> Loading STT model…
              </div>
            )}

            {ready && (
              <div className="flex items-center gap-2 text-sm text-[color:var(--user)]">
                <Mic size={14} />
                <span className="state-dot listening" />
                Listening — speak the phrase
              </div>
            )}

            <ScrollArea className="max-h-[50vh] min-h-[120px] pr-3">
              <div className="space-y-2.5">
                {results.length === 0 && ready && (
                  <p className="text-sm text-muted-foreground italic">
                    No attempts yet. Try speaking the phrase.
                  </p>
                )}
                {[...results].reverse().map(r => <AttemptRow key={r.attempt} result={r} />)}
              </div>
            </ScrollArea>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}

function AttemptRow({ result }: { result: PracticeResult }) {
  return (
    <div className="rounded-md border border-border/60 p-3 bg-card/40">
      <div className="flex items-center justify-between mb-1.5">
        <span className="text-[10px] uppercase tracking-wider text-muted-foreground">
          Attempt {result.attempt}
        </span>
      </div>
      <div className="text-sm mb-2 italic">
        "{result.heard || '(empty)'}"
      </div>
      <div className="space-y-1 text-xs">
        <DistanceRow label="commit" color="var(--user)" r={result.commit} />
        <DistanceRow label="interrupt" color="var(--claude)" r={result.interrupt} />
      </div>
    </div>
  )
}

function DistanceRow({
  label, color, r,
}: {
  label: string
  color: string
  r: { distance: number; threshold: number; matched: boolean }
}) {
  const displayDist = r.distance >= 999 ? '—' : String(r.distance)
  return (
    <div className="flex items-center justify-between">
      <span style={{ color }}>{label}</span>
      <span className="flex items-center gap-3">
        <span className="text-muted-foreground font-mono tabular-nums">
          distance {displayDist} / {r.threshold}
        </span>
        {r.matched ? (
          <span className="flex items-center gap-1 text-[color:var(--user)]">
            <Check size={12} /> match
          </span>
        ) : (
          <span className="text-muted-foreground">—</span>
        )}
      </span>
    </div>
  )
}
