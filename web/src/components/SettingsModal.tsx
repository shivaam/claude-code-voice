import { useState, useEffect } from 'react'
import { Mic as MicIcon, Check } from 'lucide-react'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Slider } from '@/components/ui/slider'
import { Separator } from '@/components/ui/separator'
import { useInputDevices } from '@/hooks/useInputDevices'

interface Triggers {
  commit: string
  interrupt: string
  fuzzy_max_edits: number
  mode: 'trigger' | 'silence' | 'both'
  silence_seconds: number
}

interface Tts {
  speed: number
}

interface Props {
  open: boolean
  onOpenChange: (open: boolean) => void
  onOpenPractice: (t: Triggers) => void
}

export function SettingsModal({ open, onOpenChange, onOpenPractice }: Props) {
  const [triggers, setTriggers] = useState<Triggers | null>(null)
  const [tts, setTts] = useState<Tts | null>(null)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { devices, deviceId, setDeviceId, refresh: refreshDevices } = useInputDevices()

  useEffect(() => {
    if (!open) return
    setSaved(false)
    setError(null)
    // Re-enumerate on open so newly plugged-in mics show up, and so labels
    // resolve if permission was granted since the last render.
    refreshDevices()
    fetch('/api/settings')
      .then(r => r.json())
      .then(data => {
        // Back-compat: older configs may not have mode/silence_seconds.
        setTriggers({
          commit: data.triggers.commit,
          interrupt: data.triggers.interrupt,
          fuzzy_max_edits: data.triggers.fuzzy_max_edits,
          mode: (data.triggers.mode ?? 'trigger') as Triggers['mode'],
          silence_seconds: data.triggers.silence_seconds ?? 15,
        })
        setTts(data.tts || { speed: 1.0 })
      })
      .catch(() => setError('Failed to load settings'))
  }, [open])

  const handleSave = async () => {
    if (!triggers || !tts) return
    setSaving(true)
    setError(null)
    try {
      const res = await fetch('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ triggers, tts }),
      })
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail || 'Save failed')
      }
      setSaved(true)
      setTimeout(() => setSaved(false), 2500)
    } catch (e: any) {
      setError(e.message || 'Save failed')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Settings</DialogTitle>
          <DialogDescription>
            Changes take effect after reconnecting to a session.
          </DialogDescription>
        </DialogHeader>

        {error && (
          <p className="text-sm text-destructive">{error}</p>
        )}

        {triggers && tts && (
          <div className="space-y-5">
            {/* Microphone input device */}
            <div className="space-y-2">
              <Label className="flex items-center gap-1.5">
                <MicIcon size={13} strokeWidth={1.75} />
                Microphone
              </Label>
              {devices.length === 0 ? (
                <p className="text-xs text-muted-foreground">
                  No input devices detected. Grant mic permission from a session first.
                </p>
              ) : (
                <div className="divide-y divide-border-soft overflow-hidden rounded-md border border-border-soft">
                  <button
                    type="button"
                    onClick={() => setDeviceId(null)}
                    className={`flex w-full items-center gap-2 px-3 py-2 text-left text-[12.5px] transition-colors ${
                      !deviceId ? 'bg-primary/10 text-foreground' : 'hover:bg-accent'
                    }`}
                  >
                    <Check size={12} strokeWidth={2.25} className={!deviceId ? 'text-primary' : 'opacity-0'} />
                    <span className="flex-1 font-medium">System default</span>
                    <span className="font-mono text-[10px] text-muted-foreground/70">auto</span>
                  </button>
                  {devices.map(d => {
                    const active = deviceId === d.deviceId
                    return (
                      <button
                        key={d.deviceId}
                        type="button"
                        onClick={() => setDeviceId(d.deviceId)}
                        className={`flex w-full items-center gap-2 px-3 py-2 text-left text-[12.5px] transition-colors ${
                          active ? 'bg-primary/10 text-foreground' : 'hover:bg-accent'
                        }`}
                        title={d.label}
                      >
                        <Check size={12} strokeWidth={2.25} className={active ? 'text-primary' : 'opacity-0'} />
                        <span className="flex-1 truncate">{d.label}</span>
                      </button>
                    )
                  })}
                </div>
              )}
              <p className="text-xs text-muted-foreground">
                Pick a different mic if another app is holding the default (e.g. a video call). Changes apply next time you click Start listening.
              </p>
            </div>

            <Separator />

            {/* Commit mode picker */}
            <div className="space-y-2">
              <Label>How do you end a turn?</Label>
              <div className="grid grid-cols-3 gap-2">
                {([
                  { k: 'trigger', title: 'Trigger', sub: 'Say a phrase' },
                  { k: 'silence', title: 'Silence', sub: 'Auto after pause' },
                  { k: 'both', title: 'Both', sub: 'Either fires' },
                ] as const).map(opt => {
                  const active = triggers.mode === opt.k
                  return (
                    <button
                      key={opt.k}
                      type="button"
                      onClick={() => setTriggers({ ...triggers, mode: opt.k })}
                      className={[
                        'rounded-md border px-2.5 py-2 text-left transition-all',
                        active
                          ? 'border-primary bg-primary/10 text-foreground'
                          : 'border-border bg-background/60 text-muted-foreground hover:text-foreground hover:border-primary/40',
                      ].join(' ')}
                    >
                      <div className="text-[12.5px] font-medium">{opt.title}</div>
                      <div className="mt-0.5 text-[10.5px] opacity-80">{opt.sub}</div>
                    </button>
                  )
                })}
              </div>
            </div>

            {/* Silence timeout slider — visible when mode uses silence */}
            {(triggers.mode === 'silence' || triggers.mode === 'both') && (
              <div className="space-y-3 rounded-md border border-border-soft bg-background/40 p-3">
                <div className="flex items-center justify-between">
                  <Label htmlFor="silence-sec">Silence before auto-commit</Label>
                  <span className="text-xs font-mono text-muted-foreground tabular-nums">
                    {triggers.silence_seconds.toFixed(0)}s
                  </span>
                </div>
                <Slider
                  id="silence-sec"
                  min={3}
                  max={60}
                  step={1}
                  value={[triggers.silence_seconds]}
                  onValueChange={(v) => setTriggers({ ...triggers, silence_seconds: v[0] })}
                />
                <div className="flex justify-between text-[10px] text-muted-foreground uppercase tracking-wider">
                  <span>3s</span>
                  <span>30s</span>
                  <span>60s</span>
                </div>
                <p className="text-xs text-muted-foreground">
                  After you stop speaking, Claude gets your turn automatically once this much time has passed.
                </p>
              </div>
            )}

            {/* Commit phrase — only relevant in trigger/both modes */}
            {(triggers.mode === 'trigger' || triggers.mode === 'both') && (
              <div className="space-y-2">
                <Label htmlFor="commit">Commit phrase</Label>
                <Input
                  id="commit"
                  value={triggers.commit}
                  onChange={e => setTriggers({ ...triggers, commit: e.target.value })}
                />
                <p className="text-xs text-muted-foreground">
                  Ends your turn. Claude sees the message and responds.
                </p>
              </div>
            )}

            {/* Interrupt phrase — always shown; needed for barge-in regardless of mode */}
            <div className="space-y-2">
              <Label htmlFor="interrupt">Interrupt phrase</Label>
              <Input
                id="interrupt"
                value={triggers.interrupt}
                onChange={e => setTriggers({ ...triggers, interrupt: e.target.value })}
              />
              <p className="text-xs text-muted-foreground">
                Cuts Claude mid-response and puts you back in listening.
              </p>
            </div>

            <div className="space-y-2">
              <Label htmlFor="edits">Fuzzy tolerance (0–10)</Label>
              <Input
                id="edits"
                type="number"
                min={0}
                max={10}
                value={triggers.fuzzy_max_edits}
                onChange={e => setTriggers({ ...triggers, fuzzy_max_edits: parseInt(e.target.value, 10) || 0 })}
                className="w-24"
              />
              <p className="text-xs text-muted-foreground">
                Higher = more forgiving to Whisper mis-hearings. Also means more false positives.
              </p>
            </div>

            <Separator />

            {/* TTS speed */}
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <Label htmlFor="tts-speed">Voice speed</Label>
                <span className="text-xs font-mono text-muted-foreground tabular-nums">
                  {tts.speed.toFixed(2)}×
                </span>
              </div>
              <Slider
                id="tts-speed"
                min={0.5}
                max={1.5}
                step={0.05}
                value={[tts.speed]}
                onValueChange={(v) => setTts({ ...tts, speed: v[0] })}
              />
              <div className="flex justify-between text-[10px] text-muted-foreground uppercase tracking-wider">
                <span>slow (0.5×)</span>
                <span>natural (1.0×)</span>
                <span>fast (1.5×)</span>
              </div>
              <p className="text-xs text-muted-foreground">
                How fast Kokoro reads Claude's responses aloud.
              </p>
            </div>
          </div>
        )}

        <DialogFooter className="sm:justify-between">
          <Button
            variant="ghost"
            onClick={() => triggers && onOpenPractice(triggers)}
            disabled={!triggers}
          >
            Practice keywords →
          </Button>
          <div className="flex items-center gap-3">
            {saved && (
              <span className="text-xs text-[color:var(--user)]">
                Saved. Reconnect to apply.
              </span>
            )}
            <Button onClick={handleSave} disabled={saving || !triggers || !tts}>
              {saving ? 'Saving…' : 'Save'}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
