import { useState, useEffect, useRef, useCallback } from 'react'
import type { ServerMessage, ClientMessage, ConversationEntry } from '../types'
import { useAudioCapture } from './useAudioCapture'

let entryId = 0
function nextId() { return `entry-${++entryId}` }

export function useVoiceSession(sessionId: string) {
  const [state, setState] = useState('IDLE')
  const [entries, setEntries] = useState<ConversationEntry[]>([])
  const [draft, setDraft] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [isConnected, setIsConnected] = useState(false)
  const wsRef = useRef<WebSocket | null>(null)
  const audioCtxRef = useRef<AudioContext | null>(null)

  // TTS playback state
  const ttsQueueRef = useRef<Float32Array[]>([])
  const ttsSampleRateRef = useRef(24000)
  const ttsPlayingRef = useRef(false)

  const { start: startMic, stop: stopMic } = useAudioCapture()

  // TTS audio playback
  const playTTSQueue = useCallback(async () => {
    if (ttsPlayingRef.current) return
    ttsPlayingRef.current = true

    if (!audioCtxRef.current) {
      audioCtxRef.current = new AudioContext({ sampleRate: ttsSampleRateRef.current })
    }
    const ctx = audioCtxRef.current

    while (ttsQueueRef.current.length > 0) {
      const samples = ttsQueueRef.current.shift()!
      const buffer = ctx.createBuffer(1, samples.length, ttsSampleRateRef.current)
      buffer.getChannelData(0).set(samples)
      const source = ctx.createBufferSource()
      source.buffer = buffer
      source.connect(ctx.destination)

      await new Promise<void>(resolve => {
        source.onended = () => resolve()
        source.start()
      })
    }

    ttsPlayingRef.current = false
  }, [])

  // Connect WebSocket
  useEffect(() => {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const wsUrl = `${protocol}//${window.location.host}/ws/${sessionId}`
    const ws = new WebSocket(wsUrl)
    wsRef.current = ws

    ws.binaryType = 'arraybuffer'

    ws.onopen = () => {
      setIsConnected(true)
      startMic(ws)
    }

    ws.onmessage = (event) => {
      if (event.data instanceof ArrayBuffer) {
        // Binary = TTS audio chunk
        const samples = new Float32Array(event.data)
        ttsQueueRef.current.push(samples)
        if (!ttsPlayingRef.current) {
          playTTSQueue()
        }
        return
      }

      // JSON = UI event
      const msg: ServerMessage = JSON.parse(event.data)
      switch (msg.type) {
        case 'state':
          setState(msg.state)
          break
        case 'draft':
          setDraft(msg.text)
          break
        case 'user_turn':
          setDraft('')
          setEntries(prev => [...prev, { id: nextId(), role: 'user', text: msg.text }])
          break
        case 'claude_turn':
          setEntries(prev => [...prev, { id: nextId(), role: 'claude', text: msg.text }])
          break
        case 'code_block':
          setEntries(prev => [...prev, {
            id: nextId(), role: 'code', text: msg.code, language: msg.language,
          }])
          break
        case 'error':
          setError(msg.message)
          break
        case 'clear_error':
          setError(null)
          break
        case 'tts_start':
          ttsSampleRateRef.current = msg.sample_rate
          ttsQueueRef.current = []
          break
        case 'tts_end':
          break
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
  }, [sessionId])

  // Send text message
  const sendText = useCallback((text: string) => {
    const ws = wsRef.current
    if (!ws || ws.readyState !== WebSocket.OPEN) return
    const msg: ClientMessage = { type: 'text_input', text }
    ws.send(JSON.stringify(msg))
  }, [])

  return { state, entries, draft, error, sendText, isConnected }
}
