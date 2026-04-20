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
  /** Resolved title: custom → ai → "" (fall back to preview if empty). */
  title?: string
  /** Which kind of title we got, so the UI can tag AI-generated ones. */
  title_source?: 'custom' | 'ai' | 'preview'
  preview: string
  project_dir: string
  project_path?: string
  project_name?: string
  mtime: number
  user_message_count?: number
}

export interface SemanticHit {
  uuid: string
  title: string
  title_source: 'custom' | 'ai' | 'preview'
  snippet: string
  summary: string
  score: number
  project_dir: string
  project_path: string
  project_name: string
  message_count: number
}
