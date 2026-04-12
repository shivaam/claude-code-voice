import { useRef, useCallback, useEffect } from 'react'

/**
 * Hook that captures mic audio with AEC (echo cancellation) and
 * sends raw PCM chunks to the WebSocket as binary frames.
 *
 * Uses AudioWorklet for low-latency PCM extraction from the mic stream.
 * The browser's built-in AEC removes speaker output from the mic input,
 * solving the echo problem that plagued the CLI version.
 */
export function useAudioCapture(ws: WebSocket | null) {
  const ctxRef = useRef<AudioContext | null>(null)
  const streamRef = useRef<MediaStream | null>(null)

  const start = useCallback(async () => {
    if (!ws || ws.readyState !== WebSocket.OPEN) return

    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
        sampleRate: 16000,
        channelCount: 1,
      },
    })

    const ctx = new AudioContext({ sampleRate: 16000 })
    const source = ctx.createMediaStreamSource(stream)

    await ctx.audioWorklet.addModule('/audio-processor.js')
    const processor = new AudioWorkletNode(ctx, 'pcm-extractor')
    source.connect(processor)

    processor.port.onmessage = (e: MessageEvent) => {
      if (ws.readyState === WebSocket.OPEN) {
        // Send raw Float32 PCM as binary frame
        ws.send(e.data as ArrayBuffer)
      }
    }

    ctxRef.current = ctx
    streamRef.current = stream
  }, [ws])

  const stop = useCallback(() => {
    streamRef.current?.getTracks().forEach(t => t.stop())
    ctxRef.current?.close()
    streamRef.current = null
    ctxRef.current = null
  }, [])

  // Cleanup on unmount
  useEffect(() => {
    return () => stop()
  }, [stop])

  return { start, stop }
}
