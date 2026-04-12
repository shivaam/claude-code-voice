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

  // Track if user is scrolled to bottom
  const handleScroll = () => {
    const el = containerRef.current
    if (!el) return
    isAtBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 50
  }

  // Auto-scroll to bottom only if user is already there
  useEffect(() => {
    if (isAtBottom.current) {
      bottomRef.current?.scrollIntoView({ behavior: 'instant' })
    }
  }, [entries, draft])

  return (
    <div
      ref={containerRef}
      onScroll={handleScroll}
      className="flex-1 overflow-y-auto px-4 py-4 space-y-4"
    >
      {entries.map(entry => {
        if (entry.role === 'code') {
          return <CodeBlock key={entry.id} language={entry.language || ''} code={entry.text} />
        }
        return <MessageBubble key={entry.id} entry={entry} />
      })}

      {/* Live draft */}
      {draft && (
        <div className="text-[var(--user-color)] opacity-50 italic">
          <span className="font-semibold">You: </span>
          {draft}
        </div>
      )}

      <div ref={bottomRef} />
    </div>
  )
}
