import type { ConversationEntry } from '../types'

interface Props {
  entry: ConversationEntry
}

export function MessageBubble({ entry }: Props) {
  const isUser = entry.role === 'user'
  const isError = entry.role === 'error'
  const isSystem = entry.role === 'system'

  const labelColor =
    isUser   ? 'var(--user)'        :
    isError  ? 'var(--destructive)' :
    isSystem ? 'var(--muted-foreground)' :
               'var(--claude)'

  const textClass =
    isError  ? 'text-destructive' :
    isSystem ? 'text-muted-foreground' :
               'text-foreground'

  const label = isUser ? 'you' : isError ? 'error' : isSystem ? '' : 'claude'

  return (
    <div>
      {label && (
        <div
          className="text-[11px] uppercase tracking-wider mb-2 font-medium"
          style={{ color: labelColor }}
        >
          {label}
        </div>
      )}
      <div className={`text-[15px] leading-relaxed whitespace-pre-wrap ${textClass}`}>
        {entry.text}
      </div>
    </div>
  )
}
