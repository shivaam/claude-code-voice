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
  // Whether the mic is currently armed. We don't auto-start because modern
  // browsers require an explicit user gesture for getUserMedia; the React
  // click-to-navigate gesture doesn't always carry through the async chain
  // reliably. Explicit "Start listening" is also better UX — the user knows
  // exactly when the mic is hot.
  const [micArmed, setMicArmed] = useState(false)
  const [micError, setMicError] = useState<string | null>(null)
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
  // Track all currently-scheduled sources so we can stop them on
  // unmount/navigation (otherwise scheduled audio keeps playing after
  // the user has clicked "back").
  const ttsSourcesRef = useRef<AudioBufferSourceNode[]>([])

  const { start: startMic, stop: stopMic, micLevel, micDevice } = useAudioCapture()

  // Stop all in-flight TTS playback immediately. Safe to call multiple times.
  const stopAllTTS = useCallback(() => {
    for (const s of ttsSourcesRef.current) {
      try {
        s.stop()
      } catch {
        /* already stopped or not yet started */
      }
    }
    ttsSourcesRef.current = []
    ttsNextStartRef.current = 0
  }, [])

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

    // Track for stop-all on navigation; self-remove when playback ends.
    ttsSourcesRef.current.push(source)
    source.onended = () => {
      ttsSourcesRef.current = ttsSourcesRef.current.filter(s => s !== source)
    }

    // Schedule: start at either currentTime (if we've fallen behind) or at
    // the end of the previously scheduled chunk (gap-free playback).
    const startTime = Math.max(ctx.currentTime, ttsNextStartRef.current)
    source.start(startTime)
    ttsNextStartRef.current = startTime + samples.length / ttsSampleRateRef.current
  }, [])

  // Load the full conversation history on mount. Runs in parallel with the
  // WebSocket connection so the user sees their chat immediately — the WS
  // handles only new events going forward.
  useEffect(() => {
    let cancelled = false
    fetch(`/api/sessions/${sessionId}/history`)
      .then(r => r.ok ? r.json() : [])
      .then((rows: Array<{role: string; text: string; language?: string}>) => {
        if (cancelled || !Array.isArray(rows)) return
        setEntries(rows.map(r => ({
          id: nextId(),
          role: r.role as ConversationEntry['role'],
          text: r.text,
          language: r.language,
        })))
      })
      .catch(() => { /* no history, that's fine */ })
    return () => { cancelled = true }
  }, [sessionId])

  // Connect WebSocket
  useEffect(() => {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const wsUrl = `${protocol}//${window.location.host}/ws/${sessionId}`
    const ws = new WebSocket(wsUrl)
    wsRef.current = ws

    ws.binaryType = 'arraybuffer'

    ws.onopen = () => {
      setIsConnected(true)
      // DO NOT auto-start mic here. The user must click "Start listening"
      // so the getUserMedia call happens inside an explicit user gesture.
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
      // Cleanup when sessionId changes or component unmounts (e.g. user
      // clicks "back"). Must:
      //   1. Stop mic capture so we don't keep sending audio.
      //   2. Stop any scheduled TTS so Claude's voice cuts immediately,
      //      not "as the browser drains the AudioContext timeline".
      //   3. Close the AudioContext to release the audio device.
      //   4. Close the WebSocket so the backend tears down the session.
      stopMic()
      stopAllTTS()
      if (audioCtxRef.current) {
        audioCtxRef.current.close().catch(() => { /* ignore */ })
        audioCtxRef.current = null
      }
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

  // Explicit start — fires inside a user gesture. Captures any permission
  // errors so the UI can tell the user what's wrong instead of silently
  // staying idle forever.
  const startListening = useCallback(async () => {
    const ws = wsRef.current
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      setMicError('Not connected yet — give it a moment.')
      return
    }
    try {
      setMicError(null)
      await startMic(ws)
      setMicArmed(true)
    } catch (e: any) {
      const msg =
        e?.name === 'NotAllowedError'
          ? 'Microphone permission denied. Allow it in the browser, then reload.'
          : e?.name === 'NotFoundError'
          ? 'No microphone found.'
          : e?.message || 'Could not start microphone.'
      setMicError(msg)
      setMicArmed(false)
    }
  }, [startMic])

  // Pause the mic (e.g. while the practice modal is open) so we don't
  // double-process the user's voice into the main session's WS.
  const pauseMic = useCallback(() => {
    stopMic()
  }, [stopMic])

  const resumeMic = useCallback(() => {
    if (!micArmed) return
    const ws = wsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) {
      startMic(ws)
    }
  }, [startMic, micArmed])

  return {
    state, entries, draft, error, sendText, isConnected,
    pauseMic, resumeMic,
    micArmed, micError, startListening, micLevel, micDevice,
  }
}
