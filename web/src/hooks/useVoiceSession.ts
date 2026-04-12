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
  // Track all currently-scheduled sources so we can stop them on
  // unmount/navigation (otherwise scheduled audio keeps playing after
  // the user has clicked "back").
  const ttsSourcesRef = useRef<AudioBufferSourceNode[]>([])

  const { start: startMic, stop: stopMic } = useAudioCapture()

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

  // Pause the mic (e.g. while the practice modal is open) so we don't
  // double-process the user's voice into the main session's WS.
  const pauseMic = useCallback(() => {
    stopMic()
  }, [stopMic])

  const resumeMic = useCallback(() => {
    const ws = wsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) {
      startMic(ws)
    }
  }, [startMic])

  return { state, entries, draft, error, sendText, isConnected, pauseMic, resumeMic }
}
