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

  // TTS playback state.
  //
  // We schedule each chunk back-to-back on the AudioContext timeline using
  // source.start(t), where t is the exact time the previous chunk ends. This
  // gives gap-free, sample-accurate playback — no jitter from awaiting
  // onended between chunks. The scheduling reference is ctx.currentTime
  // (forward-clamped so we never try to schedule in the past).
  const ttsSampleRateRef = useRef(24000)
  const ttsNextStartRef = useRef(0)

  const { start: startMic, stop: stopMic } = useAudioCapture()

  // Enqueue one TTS chunk for playback. Called synchronously per WS frame —
  // the actual audio playback happens on the AudioContext's timeline, so
  // this returns immediately after scheduling.
  const enqueueTTSChunk = useCallback((samples: Float32Array) => {
    if (!audioCtxRef.current) {
      audioCtxRef.current = new AudioContext({ sampleRate: ttsSampleRateRef.current })
    }
    const ctx = audioCtxRef.current
    // Resume the context if it was suspended (some browsers require user
    // gesture; this is a no-op once resumed).
    if (ctx.state === 'suspended') {
      ctx.resume().catch(() => { /* ignore */ })
    }

    const buffer = ctx.createBuffer(1, samples.length, ttsSampleRateRef.current)
    buffer.getChannelData(0).set(samples)
    const source = ctx.createBufferSource()
    source.buffer = buffer
    source.connect(ctx.destination)

    // Schedule: start at either currentTime (if we've fallen behind) or at
    // the end of the previously scheduled chunk (gap-free playback).
    const startTime = Math.max(ctx.currentTime, ttsNextStartRef.current)
    source.start(startTime)
    ttsNextStartRef.current = startTime + samples.length / ttsSampleRateRef.current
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
        // Binary = TTS audio chunk. Schedule immediately on AudioContext timeline.
        enqueueTTSChunk(new Float32Array(event.data))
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
          // Reset scheduling reference so the new stream starts fresh at
          // currentTime (not stacked after a stale nextStart from a long-ago
          // stream).
          ttsNextStartRef.current = 0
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
