import { useState, useEffect } from 'react'
import { Copy, Check } from 'lucide-react'
import { Button } from '@/components/ui/button'

interface Props {
  language: string
  code: string
}

export function CodeBlock({ language, code }: Props) {
  const [copied, setCopied] = useState(false)
  const [html, setHtml] = useState('')

  useEffect(() => {
    let cancelled = false
    // Rose Pine Dawn is a warm parchment-friendly light theme that sits well
    // on the ceramic cream surface. github-dark would hand back white text
    // on our white `bg-card`, which is invisible.
    const theme = 'rose-pine-dawn'
    import('shiki').then(async ({ createHighlighter }) => {
      const highlighter = await createHighlighter({
        themes: [theme],
        langs: [language || 'text'],
      })
      const highlighted = highlighter.codeToHtml(code, {
        lang: language || 'text',
        theme,
      })
      if (!cancelled) setHtml(highlighted)
    }).catch(() => {
      if (!cancelled) setHtml(`<pre class="text-foreground">${escapeHtml(code)}</pre>`)
    })
    return () => { cancelled = true }
  }, [code, language])

  const handleCopy = () => {
    navigator.clipboard.writeText(code)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  return (
    <div className="relative group rounded-lg border border-border bg-card overflow-hidden">
      <div className="flex items-center justify-between px-4 py-2 border-b border-border/50">
        <span className="text-[11px] uppercase tracking-wider text-muted-foreground">
          {language || 'code'}
        </span>
        <Button
          variant="ghost"
          size="icon"
          onClick={handleCopy}
          className="opacity-0 group-hover:opacity-100 transition-opacity h-7 w-7"
          aria-label="copy code"
        >
          {copied ? <Check size={13} /> : <Copy size={13} />}
        </Button>
      </div>
      <div
        className="text-[13px] leading-relaxed overflow-x-auto p-4 text-foreground [&_pre]:!bg-transparent [&_pre]:!m-0 [&_pre]:!p-0 [&_code]:!bg-transparent"
        dangerouslySetInnerHTML={{ __html: html || `<pre class="text-foreground">${escapeHtml(code)}</pre>` }}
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
