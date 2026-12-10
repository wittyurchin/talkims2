// Development-only barge-in latency meter (enable with ?bargein=1).
//
// The worker reports T0–T4 for each interruption on the `talkims.bargein` data topic
// (TALKIMS_BARGEIN_DIAGNOSTICS=true). Only the listener can observe T5, the moment agent
// audio goes silent, so this meter tracks the loudness of the received agent track and
// pairs it with the worker record. Times are Unix seconds; worker and browser clocks are
// comparable when both run on one machine (or NTP-synced devices, to a few ms).
//
// Limitation: it measures the decoded track, i.e. after the WebRTC jitter buffer but
// before the OS output device, which adds its own (unmeasured) latency.

const SILENCE_RMS = 0.004 // ≈ -48 dBFS
const SILENCE_RUN_S = 0.3
const POLL_MS = 10

export interface WorkerRecord {
  room: string
  episode: number
  trigger: 'voice' | 'stop_button'
  outcome: string
  t0: number | null
  t1: number | null
  t2: number | null
  t3: number | null
  t4: number | null
}

export interface BargeInRow {
  episode: number
  trigger: string
  outcome: string
  onset_to_vad_ms: number | null // T1 - T0
  vad_to_accept_ms: number | null // T2 - T1
  accept_to_cancel_ms: number | null // T3 - T2
  cancel_to_silence_ms: number | null // T5 - T3
  onset_to_silence_ms: number | null // T5 - T0 (stop button: press to silence)
  stop_press_to_local_mute_ms?: number | null
}

const nowS = () => (performance.timeOrigin + performance.now()) / 1000

export class BargeInMeter {
  private ctx: AudioContext | null = null
  private analyser: AnalyserNode | null = null
  private buf: Float32Array<ArrayBuffer> | null = null
  private timer: number | null = null
  private log: Array<[number, number]> = [] // [unix s, rms]
  private stopPressedAt: number | null = null
  private stopMutedAt: number | null = null
  readonly rows: BargeInRow[] = []

  static enabled(): boolean {
    return new URLSearchParams(window.location.search).has('bargein')
  }

  attachAgentTrack(track: MediaStreamTrack): void {
    this.ctx ??= new AudioContext()
    const src = this.ctx.createMediaStreamSource(new MediaStream([track]))
    this.analyser = this.ctx.createAnalyser()
    this.analyser.fftSize = 512
    this.buf = new Float32Array(this.analyser.fftSize)
    src.connect(this.analyser) // analysis only; playback stays on the <audio> element
    this.timer ??= window.setInterval(() => this.sample(), POLL_MS)
  }

  markStopPressed(mutedAt: number): void {
    this.stopPressedAt = nowS()
    this.stopMutedAt = mutedAt
  }

  onWorkerRecord(rec: WorkerRecord): void {
    // Wait for the silence run after the record's accept time to be observable.
    window.setTimeout(() => this.finish(rec), 1500)
  }

  close(): void {
    if (this.timer !== null) window.clearInterval(this.timer)
    this.timer = null
    void this.ctx?.close()
    this.ctx = null
  }

  private sample(): void {
    if (!this.analyser || !this.buf) return
    this.analyser.getFloatTimeDomainData(this.buf)
    let sum = 0
    for (const v of this.buf) sum += v * v
    this.log.push([nowS(), Math.sqrt(sum / this.buf.length)])
    if (this.log.length > 3000) this.log.splice(0, 1500)
  }

  private silenceStartAfter(t: number): number | null {
    let runStart: number | null = null
    for (const [ts, rms] of this.log) {
      if (ts < t) continue
      if (rms < SILENCE_RMS) {
        runStart ??= ts
        if (ts - runStart >= SILENCE_RUN_S) return runStart
      } else {
        runStart = null
      }
    }
    return null
  }

  private finish(rec: WorkerRecord): void {
    const ms = (a: number | null, b: number | null) =>
      a === null || b === null ? null : Math.round((b - a) * 1000)
    const accepted = rec.t2 ?? rec.t3
    const t5 = accepted === null ? null : this.silenceStartAfter(accepted - 0.05)
    const start = rec.trigger === 'stop_button' ? (this.stopPressedAt ?? rec.t2) : rec.t0
    const row: BargeInRow = {
      episode: rec.episode,
      trigger: rec.trigger,
      outcome: rec.outcome,
      onset_to_vad_ms: ms(rec.t0, rec.t1),
      vad_to_accept_ms: ms(rec.t1, rec.t2),
      accept_to_cancel_ms: ms(rec.t2, rec.t3),
      cancel_to_silence_ms: ms(rec.t3, t5),
      onset_to_silence_ms: ms(start, t5),
    }
    if (rec.trigger === 'stop_button') {
      row.stop_press_to_local_mute_ms = ms(this.stopPressedAt, this.stopMutedAt)
      this.stopPressedAt = this.stopMutedAt = null
    }
    this.rows.push(row)
    console.table([row])
    ;(window as unknown as { __talkimsBargeIn: BargeInRow[] }).__talkimsBargeIn = this.rows
  }
}
