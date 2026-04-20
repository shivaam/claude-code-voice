import { useRef, useCallback, useEffect, useState } from 'react'
import { getPreferredDeviceId, setPreferredDeviceId } from './useInputDevices'

/**
 * Hook that captures mic audio with AEC (echo cancellation) and
 * sends raw PCM chunks to the WebSocket as binary frames.
 *
 * Uses AudioWorklet for low-latency PCM extraction from the mic stream.
 * The browser's built-in AEC removes speaker output from the mic input,
 * solving the echo problem that plagued the CLI version.
 */
export function useAudioCapture() {
  const ctxRef = useRef<AudioContext | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  // Live peak amplitude of the last 100ms chunk, 0–1. Exposed so the UI can
  // render a level meter — if it stays at 0 while micArmed, the user knows
  // the mic is silent and to check their system settings.
  const [micLevel, setMicLevel] = useState(0)
  const [micDevice, setMicDevice] = useState<string>('')

  const start = useCallback(async (ws: WebSocket) => {
    if (!ws || ws.readyState !== WebSocket.OPEN) return

    // Read the saved preference each time start() runs, so changes made in
    // Settings take effect without a page reload.
    const savedId = getPreferredDeviceId()
    const audioConstraints: MediaTrackConstraints = {
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
      sampleRate: 16000,
      channelCount: 1,
    }
    if (savedId) {
      audioConstraints.deviceId = { exact: savedId }
    }

    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: audioConstraints })
    } catch (e: any) {
      // Saved device is unavailable — forget it, retry with default.
      if (savedId && (e?.name === 'OverconstrainedError' || e?.name === 'NotFoundError')) {
        delete audioConstraints.deviceId
        setPreferredDeviceId(null)
        stream = await navigator.mediaDevices.getUserMedia({ audio: audioConstraints })
      } else {
        throw e
      }
    }

    // Surface which device got picked so the UI can show it.
    const track = stream.getAudioTracks()[0]
    if (track) setMicDevice(track.label || 'default mic')

    const ctx = new AudioContext({ sampleRate: 16000 })
    // Some browsers create the context in 'suspended' state; explicit resume
    // inside a user gesture is a no-op if it's already running.
    if (ctx.state === 'suspended') await ctx.resume().catch(() => {})
    const source = ctx.createMediaStreamSource(stream)

    await ctx.audioWorklet.addModule('/audio-processor.js')
    const processor = new AudioWorkletNode(ctx, 'pcm-extractor')
    source.connect(processor)

    processor.port.onmessage = (e: MessageEvent) => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(e.data as ArrayBuffer)
        // Compute peak for the meter. e.data is the ArrayBuffer of Float32.
        const f = new Float32Array(e.data as ArrayBuffer)
        let peak = 0
        for (let i = 0; i < f.length; i++) {
          const a = Math.abs(f[i])
          if (a > peak) peak = a
        }
        setMicLevel(peak)
      }
    }

    ctxRef.current = ctx
    streamRef.current = stream
  }, [])

  const stop = useCallback(() => {
    streamRef.current?.getTracks().forEach(t => t.stop())
    ctxRef.current?.close()
    streamRef.current = null
    ctxRef.current = null
    setMicLevel(0)
  }, [])

  // Cleanup on unmount
  useEffect(() => {
    return () => stop()
  }, [stop])

  return { start, stop, micLevel, micDevice }
}
