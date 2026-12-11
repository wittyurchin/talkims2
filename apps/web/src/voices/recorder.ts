// Records the microphone as 16 kHz mono 16-bit PCM: the format the speaker model takes.
// Same mic processing as a call (echo cancellation, noise suppression, gain), so enrolled
// samples sound like live speech.

const RATE = 16000

export interface Recording {
  seconds(): number
  stop(): Promise<ArrayBuffer>
}

export async function startRecording(): Promise<Recording> {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  })
  const ctx = new AudioContext()
  const source = ctx.createMediaStreamSource(stream)
  const node = ctx.createScriptProcessor(4096, 1, 1)
  const chunks: Float32Array[] = []
  let length = 0
  node.onaudioprocess = (e) => {
    const data = new Float32Array(e.inputBuffer.getChannelData(0))
    chunks.push(data)
    length += data.length
  }
  source.connect(node)
  node.connect(ctx.destination)

  return {
    seconds: () => length / ctx.sampleRate,
    async stop() {
      node.disconnect()
      source.disconnect()
      stream.getTracks().forEach((t) => t.stop())
      const rate = ctx.sampleRate
      await ctx.close()
      const all = new Float32Array(length)
      let offset = 0
      for (const c of chunks) {
        all.set(c, offset)
        offset += c.length
      }
      // Resample to 16 kHz by averaging each output sample's slice of input.
      const step = rate / RATE
      const pcm = new Int16Array(Math.floor(length / step))
      for (let i = 0; i < pcm.length; i++) {
        const from = Math.floor(i * step)
        const to = Math.max(from + 1, Math.floor((i + 1) * step))
        let sum = 0
        for (let j = from; j < to; j++) sum += all[j]
        pcm[i] = Math.max(-1, Math.min(1, sum / (to - from))) * 32767
      }
      return pcm.buffer
    },
  }
}
