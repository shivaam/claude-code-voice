import { useState, useEffect, useRef } from 'react'
import { useAudioCapture } from './useAudioCapture'

export interface PracticeResult {
  attempt: number
  heard: string
  commit: { distance: number; threshold: number; matched: boolean }
  interrupt: { distance: number; threshold: number; matched: boolean }
}

interface Options {
  commit: string
  interrupt: string
  fuzzy_max_edits: number
}

/**
 * Hook for the keyword practice mode. Opens a WebSocket to /ws/practice,
 * starts mic capture, and surfaces transcription + fuzzy-distance results
 * as they arrive.
 */
export function usePracticeSession(opts: Options | null) {
  const [ready, setReady] = useState(false)
  const [results, setResults] = useState<PracticeResult[]>([])
  const [error, setError] = useState<string | null>(null)
  const [isConnected, setIsConnected] = useState(false)
  const wsRef = useRef<WebSocket | null>(null)
  const { start: startMic, stop: stopMic } = useAudioCapture()

  useEffect(() => {
    if (!opts) return
    setReady(false)
    setResults([])
    setError(null)

    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const qs = new URLSearchParams({
      commit: opts.commit,
      interrupt: opts.interrupt,
      max_edits: String(opts.fuzzy_max_edits),
    }).toString()
    const wsUrl = `${protocol}//${window.location.host}/ws/practice?${qs}`
    const ws = new WebSocket(wsUrl)
    wsRef.current = ws
    ws.binaryType = 'arraybuffer'

    ws.onopen = () => {
      setIsConnected(true)
      startMic(ws)
    }

    ws.onmessage = (event) => {
      if (event.data instanceof ArrayBuffer) return  // practice never sends audio
      let msg: any
      try {
        msg = JSON.parse(event.data)
      } catch {
        return
      }
      if (msg.type === 'ready') setReady(true)
      else if (msg.type === 'result') {
        setResults(prev => [...prev, msg as PracticeResult])
      } else if (msg.type === 'error') {
        setError(msg.message)
      }
    }

    ws.onclose = () => {
      setIsConnected(false)
      stopMic()
    }

    return () => {
      stopMic()
      ws.close()
    }
  }, [opts?.commit, opts?.interrupt, opts?.fuzzy_max_edits, startMic, stopMic])

  return { ready, results, error, isConnected }
}
