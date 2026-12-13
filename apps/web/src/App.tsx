import { useEffect, useRef, useState } from 'react'
import { AgentVoices } from './AgentVoices'
import {
  type AgentState,
  type AgentVoicePicks,
  type Latency,
  type Phase,
  SessionError,
  savedAgentVoices,
  type TranscriptItem,
  VoiceSession,
} from './voiceSession'

const PHASE_LABEL: Record<Phase, string> = {
  idle: 'Not connected',
  'requesting-mic': 'Asking for microphone…',
  'requesting-token': 'Starting session…',
  connecting: 'Connecting to LiveKit…',
  'waiting-for-agent': 'Waiting for TalkIMS agent…',
  live: 'Connected',
  reconnecting: 'Reconnecting…',
  ended: 'Conversation ended',
  error: 'Error',
}

const AGENT_LABEL: Record<AgentState, string> = {
  initializing: 'Agent starting…',
  idle: 'Agent ready',
  listening: 'Listening',
  thinking: 'Thinking…',
  speaking: 'Speaking',
}

export default function App() {
  const [phase, setPhase] = useState<Phase>('idle')
  const [error, setError] = useState<string | null>(null)
  const [agentState, setAgentState] = useState<AgentState | null>(null)
  const [speaker, setSpeaker] = useState<{ name: string; score: number } | null>(null)
  const [userSpeaking, setUserSpeaking] = useState(false)
  const [micOn, setMicOn] = useState(false)
  const [room, setRoom] = useState<string | null>(null)
  const [audioBlocked, setAudioBlocked] = useState(false)
  const [items, setItems] = useState<TranscriptItem[]>([])
  const [needsCode, setNeedsCode] = useState(false)
  const [accessCode, setAccessCode] = useState(() => sessionStorage.getItem('talkims.code') ?? '')
  const sessionRef = useRef<VoiceSession | null>(null)
  const listRef = useRef<HTMLElement>(null)
  // Follow new lines only while the user is at the bottom; scrolling up to read stops it.
  const followRef = useRef(true)
  const [atBottom, setAtBottom] = useState(true)

  function toBottom() {
    const el = listRef.current
    if (el) el.scrollTop = el.scrollHeight
  }

  function onListScroll() {
    const el = listRef.current
    if (!el) return
    const near = el.scrollHeight - el.scrollTop - el.clientHeight < 40
    followRef.current = near
    setAtBottom(near)
  }

  useEffect(() => {
    if (followRef.current) toBottom()
  }, [items])

  useEffect(() => () => void sessionRef.current?.end(), [])

  const busy = ['requesting-mic', 'requesting-token', 'connecting', 'waiting-for-agent'].includes(
    phase,
  )
  const active = phase === 'live' || phase === 'reconnecting'

  async function start() {
    setError(null)
    setItems([])
    followRef.current = true
    setAtBottom(true)
    setSpeaker(null)
    setRoom(null)
    const session = new VoiceSession({
      onRoom: setRoom,
      onPhase: (p, detail) => {
        setPhase(p)
        if (detail) setError(detail)
      },
      onAgentState: setAgentState,
      onSpeaker: setSpeaker,
      onUserSpeaking: setUserSpeaking,
      onMicEnabled: setMicOn,
      onAudioBlocked: setAudioBlocked,
      onTranscript: (item) =>
        setItems((prev) => {
          const i = prev.findIndex((x) => x.id === item.id)
          if (i === -1) return [...prev, item]
          const next = prev.slice()
          next[i] = { ...prev[i], ...item }
          return next
        }),
      onLatency: (latency) =>
        setItems((prev) => {
          const i = prev.findLastIndex((x) => x.speaker === 'agent')
          if (i === -1 || prev[i].latency) return prev
          const next = prev.slice()
          next[i] = { ...prev[i], latency }
          return next
        }),
    })
    sessionRef.current = session
    try {
      if (accessCode) sessionStorage.setItem('talkims.code', accessCode)
      await session.start(accessCode || null, savedAgentVoices())
    } catch (e) {
      sessionRef.current = null
      setPhase('error')
      if (e instanceof SessionError && e.code === 'access-code') setNeedsCode(true)
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  async function saveVoices(picks: AgentVoicePicks): Promise<string> {
    const session = sessionRef.current
    if (!session || !active) return 'Saved. Your next conversation uses these voices.'
    await session.setAgentVoices(picks)
    return 'Saved. Each agent uses its new voice from its next reply.'
  }

  async function end() {
    await sessionRef.current?.end()
    sessionRef.current = null
  }

  const listening = active && micOn && agentState === 'listening'

  return (
    <main className="app">
      <header>
        <h1>TalkIMS</h1>
        <span className={`status status-${phase}`}>{PHASE_LABEL[phase]}</span>
      </header>

      <p className="notice">TalkIMS recognises enrolled voices (Voices tab). Business features arrive in later phases.</p>

      {room && <p className="notice room">Room {room}</p>}

      <AgentVoices onSave={saveVoices} />

      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}

      {audioBlocked && active && (
        <button className="btn warn" onClick={() => void sessionRef.current?.enableAudio()}>
          Tap to enable sound
        </button>
      )}

      {active && (
        <section className="indicators" aria-live="polite">
          <div className={`pill ${listening ? 'on' : ''}`}>
            <span className={`dot ${userSpeaking ? 'pulse' : ''}`} />
            {micOn ? (userSpeaking ? 'You are speaking' : 'Mic on') : 'Mic muted'}
          </div>
          <div className={`pill agent-${agentState ?? 'none'}`}>
            {agentState ? AGENT_LABEL[agentState] : 'Agent not present'}
          </div>
          {speaker && (
            <div className="pill on">
              Recognised: {speaker.name} ({speaker.score.toFixed(2)})
            </div>
          )}
        </section>
      )}

      <section
        className="transcript"
        aria-label="Conversation transcript"
        ref={listRef}
        onScroll={onListScroll}
      >
        {items.length === 0 && (
          <p className="empty">
            {active ? 'Say something…' : 'Press Start and allow the microphone.'}
          </p>
        )}
        {items.map((it) => (
          <div key={it.id} className={`msg ${it.speaker} ${it.final ? '' : 'interim'}`}>
            <span className="who">{it.speaker === 'you' ? 'You' : 'TalkIMS'}</span>
            <span>{it.text}</span>
            {it.latency && <Timings latency={it.latency} />}
          </div>
        ))}
        {!atBottom && (
          <button className="jump" onClick={toBottom}>
            ↓ Latest
          </button>
        )}
      </section>

      <footer className="controls">
        {needsCode && !active && (
          <input
            className="code"
            type="password"
            inputMode="text"
            placeholder="Access code"
            value={accessCode}
            onChange={(e) => setAccessCode(e.target.value)}
          />
        )}
        {!active ? (
          <button className="btn primary" disabled={busy} onClick={() => void start()}>
            {busy ? PHASE_LABEL[phase] : 'Start conversation'}
          </button>
        ) : (
          <div className="row">
            <button
              className="btn"
              disabled={agentState !== 'speaking' && agentState !== 'thinking'}
              onClick={() => void sessionRef.current?.interrupt()}
            >
              Stop agent
            </button>
            <button className="btn" onClick={() => void sessionRef.current?.setMicEnabled(!micOn)}>
              {micOn ? 'Mute' : 'Unmute'}
            </button>
            <button className="btn danger" onClick={() => void end()}>
              End
            </button>
          </div>
        )}
      </footer>
    </main>
  )
}

const ms = (s?: number | null) => (s == null ? '—' : `${Math.round(s * 1000)} ms`)

// One reply's latency: the response start, and a breakdown the button opens and closes.
// The stages overlap and are measured separately, so they don't add up to the total.
function Timings({ latency: l }: { latency: Latency }) {
  const [open, setOpen] = useState(false)
  const start = l.response_start == null ? '—' : `${l.response_start.toFixed(2)} s`
  return (
    <div className="timings">
      <button className="timings-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
        Response start: <strong>{start}</strong> <span aria-hidden>{open ? '▾' : '▸'}</span>
      </button>
      {open && (
        <dl>
          <dt>End of turn</dt>
          <dd>{ms(l.end_of_turn)}</dd>
          <dt>Speech-to-text</dt>
          <dd>{ms(l.stt)}</dd>
          <dt>Speaker recognition</dt>
          <dd>{ms(l.recognition)}</dd>
          <dt>Routing (at the same time)</dt>
          <dd>{ms(l.routing)}</dd>
          {l.tools?.map((t, i) => (
            <div key={i}>
              <dt>Tool {t.name}</dt>
              <dd>{ms(t.seconds)}</dd>
            </div>
          ))}
          <dt>LLM first token</dt>
          <dd>{ms(l.llm_ttft)}</dd>
          <dt>Voice first audio</dt>
          <dd>{ms(l.tts_ttfb)}</dd>
          <dt>LLM speed</dt>
          <dd>{l.llm_tps == null ? '—' : `${Math.round(l.llm_tps)} tokens/s`}</dd>
          <dd className="timings-note">
            Measured by the agent, up to its first audio. Network and playback on this
            device come on top.
          </dd>
        </dl>
      )}
    </div>
  )
}
