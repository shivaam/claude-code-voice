// Stub — real implementation in Task 9
import type { ConversationEntry } from '../types'
interface Props { entries: ConversationEntry[]; draft: string }
export function ConversationLog(_props: Props) {
  return <div className="flex-1 overflow-y-auto px-4 py-4">conversation log (stub)</div>
}
