import { MessageSquare } from 'lucide-react'

export function EmptyState() {
  return (
    <div className="flex h-full flex-1 items-center justify-center px-8">
      <div className="max-w-md text-center">
        <div className="mx-auto mb-6 flex h-14 w-14 items-center justify-center rounded-xl border border-border-soft bg-card/60">
          <MessageSquare size={22} strokeWidth={1.5} className="text-primary/80" />
        </div>
        <p className="mb-2 text-[10px] font-medium uppercase tracking-[0.18em] text-primary/80">
          Pick up where you left off
        </p>
        <h2 className="font-display text-[30px] leading-[1.1] tracking-tight">
          Choose a session<br />
          <span className="italic text-[color:var(--claude)]">to resume out loud.</span>
        </h2>
        <p className="mt-5 text-[13.5px] leading-relaxed text-muted-foreground">
          Select a conversation from the sidebar. Once connected, say{' '}
          <span className="rounded-sm border border-border-soft bg-card/80 px-1.5 py-0.5 font-mono text-[11px] text-foreground">
            tiger go
          </span>{' '}
          to send your turn, or{' '}
          <span className="rounded-sm border border-border-soft bg-card/80 px-1.5 py-0.5 font-mono text-[11px] text-foreground">
            stop tiger
          </span>{' '}
          to interrupt Claude.
        </p>
      </div>
    </div>
  )
}
