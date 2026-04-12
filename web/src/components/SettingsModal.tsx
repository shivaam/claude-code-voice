import { useState, useEffect } from 'react'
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

interface Triggers {
  commit: string
  interrupt: string
  fuzzy_max_edits: number
}

interface Props {
  open: boolean
  onOpenChange: (open: boolean) => void
  onOpenPractice: (t: Triggers) => void
}

export function SettingsModal({ open, onOpenChange, onOpenPractice }: Props) {
  const [triggers, setTriggers] = useState<Triggers | null>(null)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    setSaved(false)
    setError(null)
    fetch('/api/settings')
      .then(r => r.json())
      .then(data => setTriggers(data.triggers))
      .catch(() => setError('Failed to load settings'))
  }, [open])

  const handleSave = async () => {
    if (!triggers) return
    setSaving(true)
    setError(null)
    try {
      const res = await fetch('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ triggers }),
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
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Settings</DialogTitle>
          <DialogDescription>
            Configure trigger keywords. Changes take effect after reconnecting.
          </DialogDescription>
        </DialogHeader>

        {error && (
          <p className="text-sm text-destructive">{error}</p>
        )}

        {triggers && (
          <div className="space-y-5">
            <div className="space-y-2">
              <Label htmlFor="commit">Commit phrase</Label>
              <Input
                id="commit"
                value={triggers.commit}
                onChange={e => setTriggers({ ...triggers, commit: e.target.value })}
              />
              <p className="text-xs text-muted-foreground">Ends your turn. Claude sees the message and responds.</p>
            </div>

            <div className="space-y-2">
              <Label htmlFor="interrupt">Interrupt phrase</Label>
              <Input
                id="interrupt"
                value={triggers.interrupt}
                onChange={e => setTriggers({ ...triggers, interrupt: e.target.value })}
              />
              <p className="text-xs text-muted-foreground">Cuts Claude mid-response and puts you back in listening.</p>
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
              <p className="text-xs text-muted-foreground">Higher = more forgiving to Whisper mis-hearings. Also means more false positives.</p>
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
            <Button onClick={handleSave} disabled={saving || !triggers}>
              {saving ? 'Saving…' : 'Save'}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
