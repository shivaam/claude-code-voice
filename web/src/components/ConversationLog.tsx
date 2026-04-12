import { useEffect, useRef } from 'react'
import type { ConversationEntry } from '../types'
import { MessageBubble } from './MessageBubble'
import { CodeBlock } from './CodeBlock'

interface Props {
  entries: ConversationEntry[]
  draft: string
}

export function ConversationLog({ entries, draft }: Props) {
  const bottomRef = useRef<HTMLDivElement>(null)
  const containerRef = useRef<HTMLDivElement>(null)
  const isAtBottom = useRef(true)

  const handleScroll = () => {
    const el = containerRef.current
    if (!el) return
    isAtBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 50
  }

  useEffect(() => {
    if (isAtBottom.current) {
      bottomRef.current?.scrollIntoView({ behavior: 'instant' })
    }
  }, [entries, draft])

  return (
    <div
      ref={containerRef}
      onScroll={handleScroll}
      className="flex-1 overflow-y-auto px-5 py-6 space-y-6"
    >
      {entries.map(entry => {
        if (entry.role === 'code') {
          return <CodeBlock key={entry.id} language={entry.language || ''} code={entry.text} />
        }
        return <MessageBubble key={entry.id} entry={entry} />
      })}

      {/* Live draft — dim italic */}
      {draft && (
        <div className="flex gap-3 opacity-60">
          <div
            className="w-0.5 rounded-full flex-shrink-0 self-stretch"
            style={{ backgroundColor: 'var(--user-color)' }}
          />
          <div className="flex-1 min-w-0">
            <div className="text-xs font-semibold mb-1.5 tracking-wide uppercase text-[var(--user-color)]">
              You
            </div>
            <div className="text-[15px] leading-relaxed whitespace-pre-wrap italic text-[var(--user-color)]">
              {draft}
            </div>
          </div>
        </div>
      )}

      <div ref={bottomRef} />
    </div>
  )
}
