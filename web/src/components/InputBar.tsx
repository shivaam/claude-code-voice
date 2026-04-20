import { useState, useCallback } from 'react'
import { Mic, ArrowUp } from 'lucide-react'
import { Input } from '@/components/ui/input'

interface Props {
  state: string
  onSend: (text: string) => void
}

export function InputBar({ state, onSend }: Props) {
  const [text, setText] = useState('')

  const handleSubmit = useCallback(() => {
    if (!text.trim()) return
    onSend(text.trim())
    setText('')
  }, [text, onSend])

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      handleSubmit()
    }
  }

  const placeholder =
    state === 'LISTENING' ? 'speak, then say the commit phrase to send' :
    state === 'SENDING'   ? 'thinking…' :
    state === 'SPEAKING'  ? 'interrupt phrase to cut claude off' :
                            'type a message, or speak'

  const canSend = text.trim().length > 0

  return (
    <div className="px-6 py-4">
      <div className="mx-auto max-w-5xl">
        <div className="flex items-center gap-2 rounded-2xl border border-border bg-card px-3 py-2 shadow-sm transition-all focus-within:border-primary/50 focus-within:shadow-[0_0_0_3px_rgba(178,90,52,0.08)]">
          <div className="flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
            <Mic size={15} strokeWidth={1.75} />
          </div>
          <Input
            type="text"
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={placeholder}
            className="h-9 flex-1 border-0 bg-transparent px-1 text-[14.5px] shadow-none placeholder:text-muted-foreground/70 focus-visible:ring-0"
          />
          <button
            type="button"
            onClick={handleSubmit}
            disabled={!canSend}
            aria-label="send"
            className="flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-xl bg-primary text-primary-foreground transition-all hover:bg-primary/90 disabled:cursor-not-allowed disabled:bg-border-soft disabled:text-muted-foreground/70"
          >
            <ArrowUp size={15} strokeWidth={2.25} />
          </button>
        </div>
        <div className="mt-2 flex items-center justify-center gap-2 text-[10.5px] text-muted-foreground/75">
          <span className="font-mono rounded-sm border border-border-soft bg-sidebar/60 px-1.5 py-[1px]">
            tiger go
          </span>
          <span>to send</span>
          <span className="text-border-soft">·</span>
          <span className="font-mono rounded-sm border border-border-soft bg-sidebar/60 px-1.5 py-[1px]">
            stop tiger
          </span>
          <span>to interrupt</span>
        </div>
      </div>
    </div>
  )
}
