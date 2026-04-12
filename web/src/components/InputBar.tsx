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

  return (
    <div className="border-t border-[var(--border)] px-4 py-3 bg-[var(--bg-input)]">
      <div className="flex items-center gap-2">
        <input
          type="text"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={
            state === 'LISTENING' ? 'Listening... say "tiger go" to commit' :
            state === 'SENDING' ? 'Claude is thinking...' :
            state === 'SPEAKING' ? 'Claude is speaking...' :
            'Type here or speak...'
          }
          className="flex-1 bg-transparent text-sm text-[var(--text)] placeholder:text-[var(--text-dim)] outline-none"
        />
        <button
          onClick={handleSubmit}
          disabled={!text.trim()}
          className="text-[var(--text-dim)] hover:text-[var(--claude-color)] disabled:opacity-30 transition-colors"
        >
          <Send size={18} />
        </button>
      </div>
    </div>
  )
}
