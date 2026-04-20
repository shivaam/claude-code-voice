import { useEffect, useMemo, useState } from 'react'
import { Mic, Search, Settings as SettingsIcon, Folder, Check, ChevronDown, Sparkles, EyeOff } from 'lucide-react'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Input } from '@/components/ui/input'
import { Button } from '@/components/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import type { SessionInfo, SemanticHit } from '../types'

interface Props {
  activeSessionId: string | null
  onSelect: (id: string) => void
  onOpenSettings: () => void
}

const ALL_FOLDERS = '__ALL__'

function groupSessions(sessions: SessionInfo[]) {
  const now = Date.now() / 1000
  const DAY = 86400
  const groups: Record<string, SessionInfo[]> = {
    'Today': [],
    'Yesterday': [],
    'Last 7 days': [],
    'Older': [],
  }
  for (const s of sessions) {
    const age = now - s.mtime
    if (age < DAY) groups['Today'].push(s)
    else if (age < 2 * DAY) groups['Yesterday'].push(s)
    else if (age < 7 * DAY) groups['Last 7 days'].push(s)
    else groups['Older'].push(s)
  }
  return groups
}

export function Sidebar({ activeSessionId, onSelect, onOpenSettings }: Props) {
  const [sessions, setSessions] = useState<SessionInfo[]>([])
  const [loading, setLoading] = useState(true)
  const [query, setQuery] = useState('')
  const [folder, setFolder] = useState<string>(ALL_FOLDERS)
  const [folderOpen, setFolderOpen] = useState(false)
  // Minimum user-message count to show a session. Default 5 hides both
  // empty sessions AND tiny "oops, opened then bailed" sessions — which are
  // almost always CLI-tool noise. Options cycle: 0 (show all), 1, 5, 10.
  const [minMessages, setMinMessages] = useState<0 | 1 | 5 | 10>(5)
  const [semantic, setSemantic] = useState(false)
  const [semanticResults, setSemanticResults] = useState<SemanticHit[]>([])
  const [semanticLoading, setSemanticLoading] = useState(false)
  const [semanticError, setSemanticError] = useState<string | null>(null)

  useEffect(() => {
    fetch('/api/sessions')
      .then(r => r.json())
      .then(setSessions)
      .finally(() => setLoading(false))
  }, [])

  // Debounced semantic search. Fires 350ms after the user stops typing while
  // semantic mode is on; clears results when query goes empty. Keeps the
  // ccsearch process load light even if the user types fast.
  useEffect(() => {
    if (!semantic) {
      setSemanticResults([])
      setSemanticError(null)
      return
    }
    const q = query.trim()
    if (!q) {
      setSemanticResults([])
      return
    }
    let cancelled = false
    setSemanticLoading(true)
    const handle = setTimeout(() => {
      const params = new URLSearchParams({ q, n: '25' })
      if (folder !== ALL_FOLDERS) params.set('project', folder)
      fetch(`/api/search?${params}`)
        .then(r => r.json())
        .then(data => {
          if (cancelled) return
          if (!Array.isArray(data)) { setSemanticResults([]); return }
          setSemanticResults(data)
          setSemanticError(data.length === 0 ? 'No semantic matches.' : null)
        })
        .catch(() => { if (!cancelled) setSemanticError('Semantic search failed.') })
        .finally(() => { if (!cancelled) setSemanticLoading(false) })
    }, 350)
    return () => { cancelled = true; clearTimeout(handle) }
  }, [semantic, query, folder])

  // Build folder facet list: { project_dir, project_name, count } sorted by
  // most sessions first. Users with many CLI-noise sessions can flip to a
  // specific project and only see those.
  const folders = useMemo(() => {
    const m = new Map<string, { project_dir: string; project_name: string; project_path: string; count: number }>()
    for (const s of sessions) {
      const key = s.project_dir
      const cur = m.get(key)
      if (cur) cur.count++
      else m.set(key, {
        project_dir: key,
        project_name: s.project_name ?? key,
        project_path: s.project_path ?? key,
        count: 1,
      })
    }
    return Array.from(m.values()).sort((a, b) => b.count - a.count || a.project_name.localeCompare(b.project_name))
  }, [sessions])

  const selectedFolder = folder === ALL_FOLDERS ? null : folders.find(f => f.project_dir === folder) ?? null

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return sessions.filter(s => {
      if (folder !== ALL_FOLDERS && s.project_dir !== folder) return false
      if ((s.user_message_count ?? 0) < minMessages) return false
      if (!q) return true
      return (
        (s.title ?? '').toLowerCase().includes(q) ||
        s.preview.toLowerCase().includes(q) ||
        // Allow searching by ANY substring of the UUID — not just a prefix —
        // so pasting "2c71" or the trailing "...8cb4" works.
        s.uuid.toLowerCase().includes(q) ||
        (s.project_path ?? s.project_dir ?? '').toLowerCase().includes(q)
      )
    })
  }, [sessions, query, folder, minMessages])

  const hiddenByMinCount = useMemo(() => {
    const eligible = folder === ALL_FOLDERS
      ? sessions
      : sessions.filter(s => s.project_dir === folder)
    return eligible.filter(s => (s.user_message_count ?? 0) < minMessages).length
  }, [sessions, folder, minMessages])

  const grouped = useMemo(() => groupSessions(filtered), [filtered])

  return (
    <aside className="flex w-[300px] flex-shrink-0 flex-col border-r-2 border-border bg-sidebar">
      {/* Brand */}
      <div className="flex items-center gap-2.5 px-4 pt-5 pb-4">
        <div className="flex h-8 w-8 items-center justify-center rounded-md bg-primary/15 ring-1 ring-primary/25">
          <Mic size={14} strokeWidth={2} className="text-primary" />
        </div>
        <div className="flex flex-col leading-none">
          <span className="font-display text-[17px] font-medium italic tracking-tight">ccvoice</span>
          <span className="mt-0.5 text-[10px] uppercase tracking-[0.14em] text-muted-foreground/80">
            Claude, out loud
          </span>
        </div>
      </div>

      {/* Search + toggles */}
      <div className="px-3 pb-2">
        <div className="relative">
          {semantic ? (
            <Sparkles
              size={13}
              strokeWidth={1.75}
              className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-primary"
            />
          ) : (
            <Search
              size={13}
              strokeWidth={1.75}
              className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-muted-foreground/70"
            />
          )}
          <Input
            value={query}
            onChange={e => setQuery(e.target.value)}
            placeholder={semantic ? 'Ask anything…' : 'Search sessions…'}
            className={`h-8 border-border-soft bg-background/60 pl-8 pr-16 text-[12.5px] placeholder:text-muted-foreground/60 focus-visible:bg-background focus-visible:ring-primary/40 ${semantic ? 'ring-1 ring-primary/30' : ''}`}
          />
          <button
            onClick={() => setSemantic(v => !v)}
            title={semantic ? 'Switch to text search' : 'Switch to semantic search (ccsearch)'}
            className={`absolute right-1 top-1 flex h-6 items-center gap-1 rounded px-1.5 text-[9.5px] font-medium uppercase tracking-[0.12em] transition-colors ${
              semantic
                ? 'bg-primary/20 text-primary'
                : 'text-muted-foreground/70 hover:bg-accent hover:text-foreground'
            }`}
          >
            <Sparkles size={10} strokeWidth={2} />
            <span>AI</span>
          </button>
        </div>
        {semantic && semanticLoading && (
          <div className="mt-1.5 px-1 text-[10px] text-muted-foreground/70">Searching…</div>
        )}
        {semantic && semanticError && !semanticLoading && (
          <div className="mt-1.5 px-1 text-[10px] text-muted-foreground/70">{semanticError}</div>
        )}
      </div>

      {/* Folder picker */}
      <div className="px-3 pb-3">
        <Popover open={folderOpen} onOpenChange={setFolderOpen}>
          <PopoverTrigger asChild>
            <button
              className="flex w-full items-center gap-2 rounded-md border border-border-soft bg-background/60 px-2.5 py-1.5 text-left text-[12px] transition-colors hover:bg-background"
              aria-label="filter by project"
            >
              <Folder size={12} strokeWidth={1.75} className="flex-shrink-0 text-muted-foreground" />
              <span className="min-w-0 flex-1 truncate">
                {selectedFolder ? (
                  <>
                    <span className="font-medium">{selectedFolder.project_name}</span>
                    <span className="ml-1.5 text-muted-foreground/70">({selectedFolder.count})</span>
                  </>
                ) : (
                  <>
                    <span className="text-muted-foreground">All projects</span>
                    <span className="ml-1.5 text-muted-foreground/60">({sessions.length})</span>
                  </>
                )}
              </span>
              <ChevronDown size={12} strokeWidth={1.75} className="flex-shrink-0 text-muted-foreground/60" />
            </button>
          </PopoverTrigger>
          <PopoverContent
            align="start"
            sideOffset={4}
            className="w-[280px] max-h-[320px] overflow-y-auto p-1"
          >
            <button
              onClick={() => { setFolder(ALL_FOLDERS); setFolderOpen(false) }}
              className={`flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-[12.5px] transition-colors ${
                folder === ALL_FOLDERS ? 'bg-primary/10 text-foreground' : 'hover:bg-accent'
              }`}
            >
              <Check size={12} strokeWidth={2.25} className={folder === ALL_FOLDERS ? 'text-primary' : 'opacity-0'} />
              <span className="flex-1 font-medium">All projects</span>
              <span className="font-mono text-[10px] tabular-nums text-muted-foreground/70">
                {sessions.length}
              </span>
            </button>
            <div className="my-1 h-px bg-border-soft" />
            {folders.map(f => (
              <button
                key={f.project_dir}
                onClick={() => { setFolder(f.project_dir); setFolderOpen(false) }}
                className={`flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-[12.5px] transition-colors ${
                  folder === f.project_dir ? 'bg-primary/10 text-foreground' : 'hover:bg-accent'
                }`}
                title={f.project_path}
              >
                <Check size={12} strokeWidth={2.25} className={folder === f.project_dir ? 'text-primary' : 'opacity-0'} />
                <span className="min-w-0 flex-1 truncate">
                  <span className="font-medium">{f.project_name}</span>
                  <span className="block truncate text-[10px] text-muted-foreground/70">
                    {f.project_path}
                  </span>
                </span>
                <span className="font-mono text-[10px] tabular-nums text-muted-foreground/70">
                  {f.count}
                </span>
              </button>
            ))}
          </PopoverContent>
        </Popover>
      </div>

      {/* Min-messages threshold (hide short/empty sessions) */}
      {!semantic && (
        <div className="px-3 pb-2">
          <button
            onClick={() => {
              const next: 0 | 1 | 5 | 10 =
                minMessages === 5 ? 10 : minMessages === 10 ? 0 : minMessages === 0 ? 1 : 5
              setMinMessages(next)
            }}
            className="flex w-full items-center gap-1.5 px-1 text-left text-[10.5px] text-muted-foreground/80 transition-colors hover:text-foreground"
            title="Click to cycle: 5 → 10 → all → 1 → 5"
          >
            <EyeOff size={11} strokeWidth={1.75} className={minMessages > 0 ? 'text-primary' : ''} />
            <span>
              {minMessages === 0
                ? 'Showing all sessions'
                : `Min ${minMessages} msg${minMessages === 1 ? '' : 's'}`}
              {hiddenByMinCount > 0 && minMessages > 0 && (
                <span className="text-muted-foreground/60"> · {hiddenByMinCount} hidden</span>
              )}
            </span>
            <span className="ml-auto font-mono text-[9.5px] uppercase tracking-[0.14em]">
              {minMessages === 0 ? 'all' : minMessages}
            </span>
          </button>
        </div>
      )}

      {/* Session list */}
      <ScrollArea className="flex-1 min-h-0">
        <div className="px-2 pb-3">
          {loading && (
            <div className="space-y-1.5 px-1">
              {[0, 1, 2, 3, 4].map(i => (
                <div
                  key={i}
                  className="h-[54px] rounded-md border border-border-soft bg-card/30 animate-pulse"
                  style={{ animationDelay: `${i * 80}ms` }}
                />
              ))}
            </div>
          )}

          {!loading && sessions.length === 0 && (
            <div className="px-3 py-8 text-center">
              <p className="font-display text-sm italic text-muted-foreground">No sessions yet.</p>
              <p className="mt-1.5 text-[11px] text-muted-foreground/70">
                Start one in Claude Code.
              </p>
            </div>
          )}

          {!semantic && !loading && sessions.length > 0 && filtered.length === 0 && (
            <div className="px-3 py-6 text-center">
              <p className="text-[12px] text-muted-foreground">
                No match for <span className="font-mono text-foreground">"{query}"</span>
              </p>
            </div>
          )}

          {/* Semantic results take over the list when active */}
          {semantic && semanticResults.length > 0 && (
            <div className="mb-3">
              <div className="mb-1.5 flex items-baseline gap-2 px-1">
                <span className="flex items-center gap-1 text-[10.5px] font-semibold uppercase tracking-[0.16em] text-primary/90">
                  <Sparkles size={10} strokeWidth={2} />
                  Semantic matches
                </span>
                <span className="h-px flex-1 bg-border-soft" />
                <span className="font-mono text-[10px] tabular-nums text-muted-foreground/60">
                  {semanticResults.length}
                </span>
              </div>
              <div className="divide-y divide-border-soft rounded-md border border-border-soft bg-card/40 overflow-hidden">
                {semanticResults.map(r => {
                  const active = r.uuid === activeSessionId
                  const displayTitle = (r.title && r.title.trim()) || r.snippet.slice(0, 120)
                  const source = r.title_source ?? 'preview'
                  // Score is embedding similarity; scale 0–1. Render as 2 digits.
                  const scorePct = Math.max(0, Math.min(1, r.score)) * 100
                  return (
                    <button
                      key={r.uuid}
                      onClick={() => onSelect(r.uuid)}
                      className={[
                        'group relative w-full px-2.5 py-2 text-left transition-colors',
                        active ? 'bg-primary/15 text-foreground' : 'text-foreground/85 hover:bg-accent',
                      ].join(' ')}
                      title={r.summary || r.snippet}
                    >
                      {active && (
                        <span className="absolute left-0 top-1.5 bottom-1.5 w-[2.5px] rounded-r-sm bg-primary" />
                      )}
                      <div className="min-w-0 pl-1.5">
                        <div
                          className="text-[12.5px] font-medium leading-snug overflow-hidden"
                          style={{
                            display: '-webkit-box',
                            WebkitLineClamp: 1,
                            WebkitBoxOrient: 'vertical',
                          }}
                        >
                          {displayTitle}
                        </div>
                        {r.snippet && (
                          <div
                            className="mt-0.5 text-[11px] leading-snug text-muted-foreground/85 overflow-hidden"
                            style={{
                              display: '-webkit-box',
                              WebkitLineClamp: 2,
                              WebkitBoxOrient: 'vertical',
                            }}
                          >
                            {r.snippet}
                          </div>
                        )}
                        <div className="mt-1 flex items-center gap-1.5">
                          <span
                            className="font-mono text-[9.5px] tabular-nums text-primary/80"
                            title={`similarity: ${r.score.toFixed(3)}`}
                          >
                            {scorePct.toFixed(0)}%
                          </span>
                          <span className="text-border">·</span>
                          <span className={`font-mono text-[9.5px] tracking-[0.06em] ${active ? 'text-primary/80' : 'text-muted-foreground/70'}`}>
                            {r.uuid.slice(0, 8)}
                          </span>
                          {r.project_name && (
                            <>
                              <span className="text-border">·</span>
                              <span className="truncate text-[10px] text-muted-foreground/80">
                                {r.project_name}
                              </span>
                            </>
                          )}
                          {source === 'ai' && (
                            <>
                              <span className="text-border">·</span>
                              <span className="font-mono text-[9px] uppercase tracking-[0.08em] text-muted-foreground/60">
                                ai
                              </span>
                            </>
                          )}
                        </div>
                      </div>
                    </button>
                  )
                })}
              </div>
            </div>
          )}

          {!semantic && !loading && Object.entries(grouped).map(([label, items]) =>
            items.length === 0 ? null : (
              <div key={label} className="mb-3">
                <div className="mb-1.5 flex items-baseline gap-2 px-1">
                  <span className="text-[10.5px] font-semibold uppercase tracking-[0.16em] text-primary/80">
                    {label}
                  </span>
                  <span className="h-px flex-1 bg-border-soft" />
                  <span className="font-mono text-[10px] tabular-nums text-muted-foreground/60">
                    {items.length}
                  </span>
                </div>
                <div className="divide-y divide-border-soft rounded-md border border-border-soft bg-card/40 overflow-hidden">
                  {items.map(s => {
                    const active = s.uuid === activeSessionId
                    // Prefer the resolved title (custom > ai > fallback-to-preview)
                    const displayTitle = (s.title && s.title.trim()) || s.preview
                    const source = s.title_source ?? 'preview'
                    return (
                      <button
                        key={s.uuid}
                        onClick={() => onSelect(s.uuid)}
                        className={[
                          'group relative w-full px-2.5 py-2 text-left transition-colors',
                          active
                            ? 'bg-primary/15 text-foreground'
                            : 'text-foreground/85 hover:bg-accent',
                        ].join(' ')}
                        title={displayTitle}
                      >
                        {active && (
                          <span className="absolute left-0 top-1.5 bottom-1.5 w-[2.5px] rounded-r-sm bg-primary" />
                        )}
                        <div className="min-w-0 pl-1.5">
                          <div
                            className="text-[12.5px] font-medium leading-snug overflow-hidden"
                            style={{
                              display: '-webkit-box',
                              WebkitLineClamp: source === 'preview' ? 2 : 1,
                              WebkitBoxOrient: 'vertical',
                            }}
                          >
                            {displayTitle || <span className="italic text-muted-foreground">untitled</span>}
                          </div>
                          <div className="mt-1 flex items-center gap-1.5">
                            <span className={`font-mono text-[9.5px] tracking-[0.06em] ${active ? 'text-primary/80' : 'text-muted-foreground/70'}`}>
                              {s.uuid.slice(0, 8)}
                            </span>
                            {s.project_name && (
                              <>
                                <span className="text-border">·</span>
                                <span className="truncate text-[10px] text-muted-foreground/80">
                                  {s.project_name}
                                </span>
                              </>
                            )}
                            {source === 'ai' && (
                              <>
                                <span className="text-border">·</span>
                                <span
                                  className="font-mono text-[9px] uppercase tracking-[0.08em] text-muted-foreground/60"
                                  title="AI-generated title"
                                >
                                  ai
                                </span>
                              </>
                            )}
                          </div>
                        </div>
                      </button>
                    )
                  })}
                </div>
              </div>
            )
          )}
        </div>
      </ScrollArea>

      {/* Footer actions — settings only. Practice lives inside Settings. */}
      <div className="border-t border-border-soft bg-sidebar/80 p-2">
        <Button
          variant="ghost"
          size="sm"
          onClick={onOpenSettings}
          className="w-full justify-start gap-2 text-muted-foreground hover:text-foreground"
        >
          <SettingsIcon size={13} strokeWidth={1.75} />
          <span className="text-[12px]">Settings</span>
        </Button>
      </div>
    </aside>
  )
}
