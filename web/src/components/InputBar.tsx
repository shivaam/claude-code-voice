// Stub — real implementation in Task 9
interface Props { state: string; onSend: (text: string) => void }
export function InputBar(_props: Props) {
  return <div className="border-t border-[var(--border)] px-4 py-3 bg-[var(--bg-input)] text-[var(--text-dim)] text-sm">input bar (stub)</div>
}
