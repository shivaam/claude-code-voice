/**
 * AudioWorklet processor that extracts raw PCM samples from the mic
 * and sends them to the main thread for WebSocket transmission.
 *
 * Runs in a dedicated audio thread — no DOM access, no WebSocket.
 * Communication with the main thread is via port.postMessage().
 */
class PCMExtractor extends AudioWorkletProcessor {
  constructor() {
    super()
    this._buffer = new Float32Array(0)
    // Send chunks every ~100ms at 16kHz = 1600 samples
    this._chunkSize = 1600
  }

  process(inputs, outputs, parameters) {
    const input = inputs[0]
    if (!input || !input[0]) return true

    const channelData = input[0] // mono
    // Append to buffer
    const newBuffer = new Float32Array(this._buffer.length + channelData.length)
    newBuffer.set(this._buffer)
    newBuffer.set(channelData, this._buffer.length)
    this._buffer = newBuffer

    // Send when we have enough samples
    while (this._buffer.length >= this._chunkSize) {
      const chunk = this._buffer.slice(0, this._chunkSize)
      this._buffer = this._buffer.slice(this._chunkSize)
      this.port.postMessage(chunk.buffer, [chunk.buffer])
    }

    return true
  }
}

registerProcessor('pcm-extractor', PCMExtractor)
