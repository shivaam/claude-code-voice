import { useEffect, useLayoutEffect, useRef } from 'react'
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
  const rootRef = useRef<HTMLDivElement | null>(null)
  // We auto-scroll on every entry change IF the user is already at bottom.
  // But on the very first time entries land (history loads async), we want
  // to pin to bottom unconditionally — otherwise the log opens showing the
  // start of a 500-message conversation, not the end.
  const didInitialScrollRef = useRef(false)

  // Query the viewport scoped to OUR ScrollArea only — there's another
  // ScrollArea in the sidebar for the session list, and an un-scoped
  // document-wide querySelector returns that one first.
  const resolveViewport = () =>
    rootRef.current?.querySelector('[data-radix-scroll-area-viewport]') as HTMLDivElement | null

  useEffect(() => {
    const viewport = resolveViewport()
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

  // Initial scroll: keep pinning to bottom for ~2s as content grows.
  // Code blocks highlight async (Shiki loads a theme + grammar lazily),
  // message bubbles may measure taller after fonts finish loading — any of
  // these can push the real bottom below where we first scrolled. A
  // ResizeObserver on the inner content handles it generically.
  useLayoutEffect(() => {
    if (entries.length === 0 || didInitialScrollRef.current) return
    didInitialScrollRef.current = true

    const viewport = viewportRef.current ?? resolveViewport()
    if (!viewport) return
    viewportRef.current = viewport

    const pinToBottom = () => { viewport.scrollTop = viewport.scrollHeight }
    // Immediate pass
    pinToBottom()
    // Follow-ups for anything that lays out later. rAF + timeouts cover
    // font swaps (~60ms), Shiki highlighting (~150-400ms per block), image
    // decoding, etc.
    requestAnimationFrame(pinToBottom)
    const handles = [50, 200, 500, 1000, 1800].map(ms => setTimeout(pinToBottom, ms))

    // Also keep pinning whenever content grows, for ~2s only — after that
    // we respect user scrolling.
    const inner = viewport.firstElementChild as HTMLElement | null
    let ro: ResizeObserver | null = null
    if (inner && typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(() => { pinToBottom() })
      ro.observe(inner)
      setTimeout(() => ro?.disconnect(), 2000)
    }

    return () => {
      handles.forEach(clearTimeout)
      ro?.disconnect()
    }
  }, [entries.length > 0])

  // Normal post-initial scroll behavior: follow the tail if user is there.
  useLayoutEffect(() => {
    if (!didInitialScrollRef.current) return
    if (isAtBottomRef.current) {
      bottomRef.current?.scrollIntoView({ behavior: 'instant', block: 'end' })
    }
  }, [entries, draft])

  return (
    <div ref={rootRef} className="flex flex-1 min-h-0 w-full">
    <ScrollArea className="flex-1 min-h-0 w-full">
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
    </div>
  )
}
