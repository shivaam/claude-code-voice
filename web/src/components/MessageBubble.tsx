import type { ConversationEntry } from '../types'

interface Props {
  entry: ConversationEntry
}

export function MessageBubble({ entry }: Props) {
  const isUser = entry.role === 'user'
  const isSystem = entry.role === 'system'
  const isError = entry.role === 'error'

  const accent =
    isUser   ? 'var(--user-color)'   :
    isError  ? 'var(--state-error)'  :
    isSystem ? 'var(--text-dim)'     :
               'var(--claude-color)'

  const label = isUser ? 'You' : isError ? 'Error' : isSystem ? '' : 'Claude'

  return (
    <div className="flex gap-3">
      {/* Colored left bar */}
      <div
        className="w-0.5 rounded-full flex-shrink-0 self-stretch"
        style={{ backgroundColor: accent, opacity: 0.7 }}
      />
      <div className="flex-1 min-w-0">
        {label && (
          <div
            className="text-xs font-semibold mb-1.5 tracking-wide uppercase"
            style={{ color: accent }}
          >
            {label}
          </div>
        )}
        <div
          className="text-[15px] leading-relaxed whitespace-pre-wrap"
          style={{
            color: isError ? 'var(--state-error)' :
                   isSystem ? 'var(--text-dim)' :
                   'var(--text)',
          }}
        >
          {entry.text}
        </div>
      </div>
    </div>
  )
}
