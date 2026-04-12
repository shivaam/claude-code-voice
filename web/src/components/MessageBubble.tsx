import type { ConversationEntry } from '../types'

interface Props {
  entry: ConversationEntry
}

export function MessageBubble({ entry }: Props) {
  const isUser = entry.role === 'user'
  const isError = entry.role === 'error'
  const isSystem = entry.role === 'system'

  const labelColor =
    isUser   ? 'var(--user-color)'   :
    isError  ? 'var(--state-error)'  :
    isSystem ? 'var(--text-dim)'     :
               'var(--claude-color)'

  const textColor =
    isError  ? 'var(--state-error)' :
    isSystem ? 'var(--text-dim)'    :
               'var(--text)'

  const label = isUser ? 'you' : isError ? 'error' : isSystem ? '' : 'claude'

  return (
    <div>
      {label && (
        <div
          className="text-[11px] uppercase tracking-wider mb-1.5"
          style={{ color: labelColor }}
        >
          {label}
        </div>
      )}
      <div
        className="text-[15px] leading-relaxed whitespace-pre-wrap"
        style={{ color: textColor }}
      >
        {entry.text}
      </div>
    </div>
  )
}
