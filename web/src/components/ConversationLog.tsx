import { useEffect, useRef } from 'react'
import { ScrollArea } from '@/components/ui/scroll-area'
import type { ConversationEntry } from '../types'
import { MessageBubble } from './MessageBubble'
import { CodeBlock } from './CodeBlock'

interface Props {
  entries: ConversationEntry[]
  draft: string
}

export function ConversationLog({ entries, draft }: Props) {
  const bottomRef = useRef<HTMLDivElement>(null)
  const isAtBottomRef = useRef(true)
  const viewportRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const viewport = document.querySelector('[data-radix-scroll-area-viewport]') as HTMLDivElement | null
    if (!viewport) return
    viewportRef.current = viewport
    const handle = () => {
      isAtBottomRef.current =
        viewport.scrollHeight - viewport.scrollTop - viewport.clientHeight < 50
    }
    viewport.addEventListener('scroll', handle)
    handle()
    return () => viewport.removeEventListener('scroll', handle)
  }, [])

  useEffect(() => {
    if (isAtBottomRef.current) {
      bottomRef.current?.scrollIntoView({ behavior: 'instant', block: 'end' })
    }
  }, [entries, draft])

  return (
    <ScrollArea className="flex-1 min-h-0">
      <div className="max-w-5xl mx-auto px-8 py-10 space-y-8">
        {entries.map(entry =>
          entry.role === 'code' ? (
            <CodeBlock key={entry.id} language={entry.language || ''} code={entry.text} />
          ) : (
            <MessageBubble key={entry.id} entry={entry} />
          )
        )}

        {draft && (
          <div>
            <div className="text-[11px] uppercase tracking-wider text-[color:var(--user)] opacity-60 mb-2">
              you
            </div>
            <div className="text-[15px] leading-relaxed text-[color:var(--user)] opacity-60 italic whitespace-pre-wrap">
              {draft}
            </div>
          </div>
        )}

        <div ref={bottomRef} className="h-1" />
      </div>
    </ScrollArea>
  )
}
