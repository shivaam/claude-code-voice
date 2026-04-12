import { useState, useCallback } from 'react'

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
    state === 'LISTENING' ? 'speak, then say the commit phrase' :
    state === 'SENDING'   ? 'thinking…' :
    state === 'SPEAKING'  ? 'speaking — interrupt phrase to cut' :
                            'type a message'

  return (
    <div className="px-8 py-4">
      <div className="max-w-3xl mx-auto">
        <input
          type="text"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={placeholder}
          className="w-full bg-transparent text-[15px] text-[var(--text)] placeholder:text-[var(--text-dim)] outline-none border-t border-[var(--border)] pt-4"
        />
      </div>
    </div>
  )
}
