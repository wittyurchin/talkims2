// TalkIMS P1 voice session: obtains a room token from the TalkIMS API and connects to
// LiveKit Cloud. No LiveKit or provider secrets ever reach the browser; the API returns
// only a short-lived, room-scoped participant token.

import {
  ConnectionState,
  DisconnectReason,
  type Participant,
  ParticipantKind,
  RemoteAudioTrack,
  type RemoteParticipant,
  type RemoteTrack,
  Room,
  RoomEvent,
  Track,
  type TextStreamReader,
} from 'livekit-client'

import { BargeInMeter, type WorkerRecord } from './bargeinMeter'

export type AgentState = 'initializing' | 'idle' | 'listening' | 'thinking' | 'speaking'

export type Phase =
  | 'idle'
  | 'requesting-mic'
  | 'requesting-token'
  | 'connecting'
  | 'waiting-for-agent'
  | 'live'
  | 'reconnecting'
  | 'ended'
  | 'error'

export interface TranscriptItem {
  id: string
  speaker: 'you' | 'agent'
  text: string
  final: boolean
  latency?: Latency // agent replies, once the worker reports it
}

/** One reply's latency as the agent measured it, in seconds; missing = not measured.
 *  Agent side: response_start ends when the reply's first audio leaves the agent, before
 *  the network and this device's playback. */
export interface Latency {
  response_start?: number | null
  end_of_turn?: number | null
  stt?: number | null
  recognition?: number | null
  routing?: number | null
  llm_ttft?: number | null
  llm_tps?: number | null
  tts_ttfb?: number | null
  tools?: { name: string; seconds: number }[]
}

export interface SessionCallbacks {
  onPhase(phase: Phase, detail?: string): void
  onAgentState(state: AgentState | null): void
  onUserSpeaking(speaking: boolean): void
  onTranscript(item: TranscriptItem): void
  onLatency?(latency: Latency): void // for the latest agent reply
  onAudioBlocked(blocked: boolean): void
  /** Who the agent recognised from the caller's voice (familiarity, not sign-in). */
  onSpeaker?(speaker: { name: string; score: number } | null): void // null: voice not recognised
  onMicEnabled(enabled: boolean): void
  /** The call's room name: the key its stored transcript is filed under. */
  onRoom?(name: string): void
}

export type AgentVoicePicks = Record<string, string> // agent -> person (voice picker)
export const AGENT_VOICES_KEY = 'talkims.agentVoices' // saved on this device

export function savedAgentVoices(): AgentVoicePicks {
  try {
    return JSON.parse(localStorage.getItem(AGENT_VOICES_KEY) ?? '{}') as AgentVoicePicks
  } catch {
    return {}
  }
}

export class SessionError extends Error {
  code: 'mic' | 'access-code' | 'api' | 'livekit' | 'agent'
  constructor(code: SessionError['code'], message: string) {
    super(message)
    this.code = code
  }
}

const CONNECT_TIMEOUT_MS = 15_000
const AGENT_JOIN_TIMEOUT_MS = 20_000
const RPC_INTERRUPT = 'talkims.interrupt'
const RPC_AGENT_VOICES = 'talkims.agent_voices'
const BARGEIN_TOPIC = 'talkims.bargein'

interface VoiceSessionResponse {
  server_url: string
  room_name: string
  participant_identity: string
  participant_token: string
  expires_in_seconds: number
  authenticated: boolean
}

export class VoiceSession {
  private room: Room | null = null
  private audioEls: HTMLMediaElement[] = []
  private agentIdentity: string | null = null
  private endedByUser = false
  // The agent said goodbye and hung up on purpose (goodbye or silence): not an error.
  private endedByAgent = false
  private cb: SessionCallbacks
  private agentAudio: RemoteAudioTrack | null = null
  // Set by the Stop button: agent audio is muted locally until the agent's next turn.
  private stopMuted = false
  private meter: BargeInMeter | null = BargeInMeter.enabled() ? new BargeInMeter() : null

  constructor(cb: SessionCallbacks) {
    this.cb = cb
  }

  /** agentVoices: the voice picker's {agent: person}, used from the agent's greeting on. */
  async start(accessCode: string | null, agentVoices: Record<string, string> = {}): Promise<void> {
    this.endedByUser = false

    // 1. Microphone permission first, so the error is about the mic, not the network.
    this.cb.onPhase('requesting-mic')
    await ensureMicrophonePermission()

    // 2. Room token from the TalkIMS API (same origin; proxied in dev).
    this.cb.onPhase('requesting-token')
    const grant = await requestVoiceSession(accessCode, agentVoices)
    this.cb.onRoom?.(grant.room_name)

    // 3. Connect to LiveKit Cloud.
    this.cb.onPhase('connecting')
    const room = new Room({ adaptiveStream: true, dynacast: true })
    this.room = room
    this.wireRoomEvents(room)
    try {
      await withTimeout(
        room.connect(grant.server_url, grant.participant_token, { autoSubscribe: true }),
        CONNECT_TIMEOUT_MS,
        'Timed out connecting to LiveKit Cloud.',
      )
    } catch (e) {
      this.cleanup()
      throw new SessionError(
        'livekit',
        `Could not connect to LiveKit Cloud: ${errorMessage(e)}. Check your network and try again.`,
      )
    }

    // Unlock audio playback inside the user's tap (required by iOS Safari).
    await room.startAudio().catch(() => undefined)
    this.cb.onAudioBlocked(!room.canPlaybackAudio)

    try {
      await room.localParticipant.setMicrophoneEnabled(true, {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      })
      this.cb.onMicEnabled(true)
    } catch (e) {
      this.cleanup()
      throw new SessionError('mic', `Could not publish the microphone: ${errorMessage(e)}`)
    }

    // 4. Wait for the TalkIMS agent to be dispatched and join.
    this.cb.onPhase('waiting-for-agent')
    try {
      await withTimeout(
        this.waitForAgent(room),
        AGENT_JOIN_TIMEOUT_MS,
        'The TalkIMS agent did not join. Is the agent worker running and connected to LiveKit Cloud?',
      )
    } catch (e) {
      this.cleanup()
      throw new SessionError('agent', errorMessage(e))
    }
    this.cb.onPhase('live')
  }

  async interrupt(): Promise<void> {
    if (!this.room || !this.agentIdentity) return
    // Silence playback immediately on this device, then tell the worker to cancel the
    // reply so it stops publishing it. The local mute lifts when the agent starts a new
    // turn, so the rest of the cancelled reply can never be heard.
    if (this.agentAudio) {
      this.agentAudio.setVolume(0)
      this.stopMuted = true
      this.meter?.markStopPressed((performance.timeOrigin + performance.now()) / 1000)
    }
    try {
      await this.room.localParticipant.performRpc({
        destinationIdentity: this.agentIdentity,
        method: RPC_INTERRUPT,
        payload: '',
        responseTimeout: 5_000,
      })
    } catch (e) {
      console.warn('interrupt RPC failed', e)
    }
  }

  /** Change the agents' voices mid-call; each agent uses its new voice from its next reply. */
  async setAgentVoices(picks: Record<string, string>): Promise<void> {
    if (!this.room || !this.agentIdentity) return
    await this.room.localParticipant.performRpc({
      destinationIdentity: this.agentIdentity,
      method: RPC_AGENT_VOICES,
      payload: JSON.stringify(picks),
      responseTimeout: 5_000,
    })
  }

  async setMicEnabled(enabled: boolean): Promise<void> {
    if (!this.room) return
    await this.room.localParticipant.setMicrophoneEnabled(enabled)
    this.cb.onMicEnabled(enabled)
  }

  async enableAudio(): Promise<void> {
    if (!this.room) return
    await this.room.startAudio()
    this.cb.onAudioBlocked(!this.room.canPlaybackAudio)
  }

  async end(): Promise<void> {
    this.endedByUser = true
    await this.room?.disconnect()
    this.cleanup()
    this.cb.onPhase('ended')
  }

  private waitForAgent(room: Room): Promise<void> {
    return new Promise((resolve) => {
      const check = (p: Participant) => {
        if (isAgent(p)) {
          this.agentIdentity = p.identity
          this.cb.onAgentState(agentStateOf(p))
          room.off(RoomEvent.ParticipantConnected, check)
          resolve()
        }
      }
      for (const p of room.remoteParticipants.values()) check(p)
      if (!this.agentIdentity) room.on(RoomEvent.ParticipantConnected, check)
    })
  }

  private wireRoomEvents(room: Room): void {
    room
      .on(RoomEvent.TrackSubscribed, (track: RemoteTrack, _pub, participant) => {
        if (track.kind === Track.Kind.Audio && isAgent(participant)) {
          if (track instanceof RemoteAudioTrack) this.agentAudio = track
          this.meter?.attachAgentTrack(track.mediaStreamTrack)
          const el = track.attach()
          el.setAttribute('playsinline', 'true')
          document.body.appendChild(el)
          this.audioEls.push(el)
        }
      })
      .on(RoomEvent.TrackUnsubscribed, (track: RemoteTrack) => {
        track.detach().forEach((el) => el.remove())
      })
      .on(RoomEvent.ParticipantAttributesChanged, (changed, participant) => {
        if (!isAgent(participant)) return
        if (participant.attributes['talkims.call_ended']) this.endedByAgent = true
        if ('talkims.speaker' in changed) {
          // the person speaking changed; '' means nobody is recognised now
          const speaker = changed['talkims.speaker']
          this.cb.onSpeaker?.(speaker ? JSON.parse(speaker) : null)
        }
        const state = agentStateOf(participant)
        if (this.stopMuted && (state === 'thinking' || state === 'speaking')) {
          // the stopped reply was cancelled on the worker; this is a new turn
          this.agentAudio?.setVolume(1)
          this.stopMuted = false
        }
        this.cb.onAgentState(state)
      })
      .on(RoomEvent.DataReceived, (payload, _participant, _kind, topic) => {
        if (topic !== BARGEIN_TOPIC || !this.meter) return
        this.meter.onWorkerRecord(JSON.parse(new TextDecoder().decode(payload)) as WorkerRecord)
      })
      .on(RoomEvent.ParticipantDisconnected, (p: RemoteParticipant) => {
        if (p.identity === this.agentIdentity && !this.endedByUser) {
          this.cb.onAgentState(null)
          if (this.endedByAgent) this.cb.onPhase('ended')
          else this.cb.onPhase('error', 'The agent left the conversation. Start a new one to continue.')
          this.endedByUser = true // the outcome is shown; the disconnect below adds nothing
          void room.disconnect()
        }
      })
      .on(RoomEvent.ActiveSpeakersChanged, (speakers: Participant[]) => {
        this.cb.onUserSpeaking(speakers.some((s) => s.identity === room.localParticipant.identity))
      })
      .on(RoomEvent.AudioPlaybackStatusChanged, () => {
        this.cb.onAudioBlocked(!room.canPlaybackAudio)
      })
      .on(RoomEvent.ConnectionStateChanged, (state: ConnectionState) => {
        if (state === ConnectionState.Reconnecting) this.cb.onPhase('reconnecting')
        if (state === ConnectionState.Connected && this.agentIdentity) this.cb.onPhase('live')
      })
      .on(RoomEvent.Disconnected, (reason?: DisconnectReason) => {
        this.cleanup()
        if (this.endedByUser) return
        if (this.endedByAgent) this.cb.onPhase('ended')
        else this.cb.onPhase('error', describeDisconnect(reason))
      })

    room.registerTextStreamHandler('lk.transcription', (reader, participantInfo) => {
      void this.readTranscription(reader, participantInfo.identity, room)
    })
    room.registerTextStreamHandler('talkims.latency', async (reader) => {
      this.cb.onLatency?.(JSON.parse(await reader.readAll()))
    })
  }

  private async readTranscription(reader: TextStreamReader, identity: string, room: Room) {
    const attrs = reader.info.attributes ?? {}
    const id = attrs['lk.segment_id'] ?? reader.info.id
    const speaker: TranscriptItem['speaker'] =
      identity === room.localParticipant.identity ? 'you' : 'agent'
    let text = ''
    for await (const chunk of reader) {
      text += chunk
      this.cb.onTranscript({ id, speaker, text, final: false })
    }
    this.cb.onTranscript({ id, speaker, text, final: attrs['lk.transcription_final'] !== 'false' })
  }

  private cleanup(): void {
    this.meter?.close()
    this.agentAudio = null
    this.stopMuted = false
    this.audioEls.forEach((el) => el.remove())
    this.audioEls = []
    this.room?.unregisterTextStreamHandler('lk.transcription')
    this.room?.unregisterTextStreamHandler('talkims.latency')
    this.room?.removeAllListeners()
    this.room = null
    this.agentIdentity = null
    this.cb.onMicEnabled(false)
    this.cb.onAgentState(null)
    this.cb.onUserSpeaking(false)
  }
}

function isAgent(p: Participant): boolean {
  return p.kind === ParticipantKind.AGENT
}

function agentStateOf(p: Participant): AgentState | null {
  return (p.attributes['lk.agent.state'] as AgentState | undefined) ?? null
}

async function ensureMicrophonePermission(): Promise<void> {
  if (!window.isSecureContext) {
    throw new SessionError(
      'mic',
      'Microphone access needs a secure page (HTTPS or localhost). Open the app over https://.',
    )
  }
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new SessionError('mic', 'This browser does not support microphone access.')
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    stream.getTracks().forEach((t) => t.stop())
  } catch (e) {
    const name = e instanceof DOMException ? e.name : ''
    if (name === 'NotAllowedError' || name === 'SecurityError') {
      throw new SessionError(
        'mic',
        'Microphone permission was denied. Allow microphone access in your browser settings and try again.',
      )
    }
    if (name === 'NotFoundError') {
      throw new SessionError('mic', 'No microphone was found on this device.')
    }
    throw new SessionError('mic', `Could not access the microphone: ${errorMessage(e)}`)
  }
}

async function requestVoiceSession(
  accessCode: string | null,
  agentVoices: Record<string, string>,
): Promise<VoiceSessionResponse> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (accessCode) headers['X-TalkIMS-Access-Code'] = accessCode
  let res: Response
  try {
    res = await withTimeout(
      fetch('/api/voice/session', {
        method: 'POST',
        headers,
        body: JSON.stringify({ agent_voices: agentVoices }),
      }),
      10_000,
      'timed out',
    )
  } catch (e) {
    throw new SessionError('api', `The TalkIMS API is not reachable (${errorMessage(e)}).`)
  }
  if (res.status === 401) throw new SessionError('access-code', 'An access code is required.')
  if (res.status === 429) {
    throw new SessionError('api', 'Too many attempts. Wait a minute and try again.')
  }
  if (res.status === 502 || res.status === 503 || res.status === 504) {
    throw new SessionError('api', 'The TalkIMS API is not reachable. Is the API server running?')
  }
  if (!res.ok) throw new SessionError('api', `The TalkIMS API returned an error (${res.status}).`)
  return (await res.json()) as VoiceSessionResponse
}

function describeDisconnect(reason?: DisconnectReason): string {
  switch (reason) {
    case DisconnectReason.ROOM_DELETED:
      return 'The conversation was closed by the server.'
    case DisconnectReason.DUPLICATE_IDENTITY:
      return 'This conversation was opened somewhere else.'
    case DisconnectReason.JOIN_FAILURE:
      return 'Could not join the conversation room.'
    case DisconnectReason.SIGNAL_CLOSE:
    case DisconnectReason.STATE_MISMATCH:
      return 'Lost connection to LiveKit Cloud. Check your network and start again.'
    default:
      return 'The connection ended unexpectedly. Start a new conversation to continue.'
  }
}

function withTimeout<T>(p: Promise<T>, ms: number, message: string): Promise<T> {
  return new Promise((resolve, reject) => {
    const t = setTimeout(() => reject(new Error(message)), ms)
    p.then(
      (v) => {
        clearTimeout(t)
        resolve(v)
      },
      (e) => {
        clearTimeout(t)
        reject(e)
      },
    )
  })
}

function errorMessage(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}
