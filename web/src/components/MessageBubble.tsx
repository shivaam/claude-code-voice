import type { ConversationEntry } from '../types'

interface Props {
  entry: ConversationEntry
}

export function MessageBubble({ entry }: Props) {
  const isUser = entry.role === 'user'
  const isSystem = entry.role === 'system'
  const isError = entry.role === 'error'

  return (
    <div>
      <div
        className="text-xs font-semibold mb-1"
        style={{
          color: isUser ? 'var(--user-color)' :
                 isError ? 'var(--error-color)' :
                 isSystem ? 'var(--text-dim)' :
                 'var(--claude-color)',
        }}
      >
        {isUser ? 'You' : isError ? 'Error' : isSystem ? '' : 'Claude'}
      </div>
      <div
        className="text-sm leading-relaxed whitespace-pre-wrap"
        style={{
          color: isError ? 'var(--error-color)' :
                 isSystem ? 'var(--text-dim)' :
                 'var(--text)',
        }}
      >
        {entry.text}
      </div>
    </div>
  )
}
