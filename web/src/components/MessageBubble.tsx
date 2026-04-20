import type { ConversationEntry } from '../types'

interface Props {
  entry: ConversationEntry
}

export function MessageBubble({ entry }: Props) {
  const isUser = entry.role === 'user'
  const isError = entry.role === 'error'
  const isSystem = entry.role === 'system'

  if (isError) {
    return (
      <div className="rounded-md border border-destructive/40 bg-destructive/10 px-4 py-3 text-[14px] text-destructive">
        <div className="mb-1 text-[10px] font-medium uppercase tracking-[0.14em]">error</div>
        <div className="whitespace-pre-wrap">{entry.text}</div>
      </div>
    )
  }

  if (isSystem) {
    return (
      <div className="text-center">
        <div className="font-display text-[13px] italic text-muted-foreground">
          {entry.text}
        </div>
      </div>
    )
  }

  const labelColor = isUser ? 'var(--user)' : 'var(--claude)'
  const bubbleClass = isUser
    ? 'border-[color:var(--user)]/20 bg-[color:var(--user)]/[0.06]'
    : 'border-[color:var(--claude)]/20 bg-[color:var(--claude)]/[0.05]'
  const alignClass = isUser ? 'ml-auto mr-0' : 'mr-auto ml-0'

  const label = isUser ? 'you' : 'claude'
  const initial = isUser ? 'Y' : 'C'

  // Detect backend-inserted "─── previous turn ───\n..." marker and render it
  // as a clean typographic divider inside the bubble.
  let previousTurn: string | null = null
  let body = entry.text
  const m = body.match(/^─{2,}\s*previous turn\s*─{2,}\n?/)
  if (m) {
    previousTurn = 'previous turn'
    body = body.slice(m[0].length)
  }

  return (
    <div className={`max-w-[82%] ${alignClass}`}>
      <div className={`flex items-start gap-3 ${isUser ? 'flex-row-reverse' : ''}`}>
        <div
          className="mt-1 flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-full border border-border-soft font-display text-[11px] italic"
          style={{ color: labelColor, backgroundColor: 'var(--panel)' }}
        >
          {initial}
        </div>
        <div className={`min-w-0 flex-1 rounded-xl border px-4 py-3 ${bubbleClass}`}>
          <div
            className="mb-1.5 text-[10px] font-medium uppercase tracking-[0.14em]"
            style={{ color: labelColor }}
          >
            {label}
          </div>
          {previousTurn && (
            <div className="mb-2.5 flex items-center gap-2.5 text-[10px] uppercase tracking-[0.16em] text-muted-foreground/80">
              <span className="h-px flex-1 bg-border-soft" />
              <span className="font-display italic normal-case tracking-normal text-[11px]">
                {previousTurn}
              </span>
              <span className="h-px flex-1 bg-border-soft" />
            </div>
          )}
          <div className="whitespace-pre-wrap text-[14.5px] leading-relaxed text-foreground/95">
            {body}
          </div>
        </div>
      </div>
    </div>
  )
}
