// Backend → Browser messages
export type ServerMessage =
  | { type: 'state'; state: string }
  | { type: 'draft'; text: string }
  | { type: 'user_turn'; text: string }
  | { type: 'claude_turn'; text: string }
  | { type: 'code_block'; language: string; code: string }
  | { type: 'error'; message: string }
  | { type: 'clear_error' }
  | { type: 'tts_start'; sample_rate: number; total_samples: number }
  | { type: 'tts_end' }
  | { type: 'metrics'; turn: number; cost_usd: number; stt_speed: number }

// Browser → Backend messages
export type ClientMessage =
  | { type: 'text_input'; text: string }
  | { type: 'command'; action: 'pause' | 'resume' | 'stop' }

export interface ConversationEntry {
  id: string
  role: 'user' | 'claude' | 'code' | 'error' | 'system'
  text: string
  language?: string  // for code blocks
}

export interface SessionInfo {
  uuid: string
  preview: string
  project_dir: string
  mtime: number
}
