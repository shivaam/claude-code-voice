import { useState, useCallback } from 'react'
import { Send } from 'lucide-react'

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
    state === 'LISTENING' ? 'Listening… say "tiger go" when you are done' :
    state === 'SENDING'   ? 'Claude is thinking…' :
    state === 'SPEAKING'  ? 'Claude is speaking… say "stop tiger" to interrupt' :
                            'Type a message or speak'

  return (
    <div className="border-t border-[var(--border)] px-5 py-4 bg-[var(--bg)]">
      <div className="flex items-center gap-3 px-4 py-2.5 rounded-lg bg-[var(--bg-elevated)] border border-[var(--border)] focus-within:border-[var(--accent)] transition-colors">
        <input
          type="text"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={placeholder}
          className="flex-1 bg-transparent text-[15px] text-[var(--text)] placeholder:text-[var(--text-dim)] outline-none"
        />
        <button
          onClick={handleSubmit}
          disabled={!text.trim()}
          className="text-[var(--text-dim)] hover:text-[var(--accent)] disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
          aria-label="send"
        >
          <Send size={18} />
        </button>
      </div>
    </div>
  )
}
