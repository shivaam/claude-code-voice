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
      className="flex-1 overflow-y-auto px-8 py-8"
    >
      <div className="max-w-5xl mx-auto space-y-8">
        {entries.map(entry => {
          if (entry.role === 'code') {
            return <CodeBlock key={entry.id} language={entry.language || ''} code={entry.text} />
          }
          return <MessageBubble key={entry.id} entry={entry} />
        })}

        {draft && (
          <div>
            <div className="text-[11px] uppercase tracking-wider text-[var(--user-color)] opacity-60 mb-1.5">
              you
            </div>
            <div className="text-[15px] leading-relaxed text-[var(--user-color)] opacity-60 italic whitespace-pre-wrap">
              {draft}
            </div>
          </div>
        )}

        <div ref={bottomRef} />
      </div>
    </div>
  )
}
