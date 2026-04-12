import { useState, useCallback } from 'react'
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

  return (
    <div className="border-t border-border/50 px-6 py-4">
      <div className="max-w-5xl mx-auto">
        <Input
          type="text"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={placeholder}
          className="bg-transparent border-0 shadow-none h-10 text-[15px] px-0 focus-visible:ring-0"
        />
      </div>
    </div>
  )
}
