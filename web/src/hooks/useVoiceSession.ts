// Stub — real implementation in Task 8
import type { ConversationEntry } from '../types'

export function useVoiceSession(_sessionId: string) {
  const state: string = 'IDLE'
  const entries: ConversationEntry[] = []
  const draft: string = ''
  const error: string | null = null
  const sendText = (_text: string) => { /* stub */ }
  return { state, entries, draft, error, sendText, isConnected: false }
}
