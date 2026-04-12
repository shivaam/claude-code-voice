import { useState, useEffect } from 'react'
import { Copy, Check } from 'lucide-react'

interface Props {
  language: string
  code: string
}

export function CodeBlock({ language, code }: Props) {
  const [copied, setCopied] = useState(false)
  const [html, setHtml] = useState('')

  useEffect(() => {
    let cancelled = false
    import('shiki').then(async ({ createHighlighter }) => {
      const highlighter = await createHighlighter({
        themes: ['github-dark'],
        langs: [language || 'text'],
      })
      const highlighted = highlighter.codeToHtml(code, {
        lang: language || 'text',
        theme: 'github-dark',
      })
      if (!cancelled) setHtml(highlighted)
    }).catch(() => {
      if (!cancelled) setHtml(`<pre>${escapeHtml(code)}</pre>`)
    })
    return () => { cancelled = true }
  }, [code, language])

  const handleCopy = () => {
    navigator.clipboard.writeText(code)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  return (
    <div
      className="relative group rounded-lg bg-[var(--bg-code)] border border-[var(--border)] overflow-hidden shadow-lg shadow-black/20"
      style={{ borderLeftColor: 'var(--code-color)', borderLeftWidth: '3px' }}
    >
      <div className="flex justify-between items-center px-4 py-2 text-xs text-[var(--text-dim)] border-b border-[var(--border)] uppercase tracking-wide">
        <span>{language || 'code'}</span>
        <button
          onClick={handleCopy}
          className="opacity-0 group-hover:opacity-100 transition-opacity text-[var(--text-dim)] hover:text-[var(--code-color)]"
          aria-label="copy code"
        >
          {copied ? <Check size={14} /> : <Copy size={14} />}
        </button>
      </div>
      <div
        className="p-4 text-sm overflow-x-auto [&_pre]:!bg-transparent [&_pre]:!m-0 [&_pre]:!p-0"
        dangerouslySetInnerHTML={{ __html: html || `<pre>${escapeHtml(code)}</pre>` }}
      />
    </div>
  )
}

function escapeHtml(s: string): string {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;')
}
