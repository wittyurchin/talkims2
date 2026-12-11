import { useCallback, useEffect, useRef, useState } from 'react'
import { type Recording, startRecording } from './recorder'
import './voices.css'

interface Sample {
  id: string
  language: string
  seconds: number
}
interface Person {
  id: string
  name: string
  code: string
  role: string | null
  site: string | null
  samples: Sample[]
}
interface Option {
  id: string
  name: string
}
interface Overview {
  people: Person[]
  roles: Option[]
  sites: Option[]
  threshold: number
  gap: number
}
interface Score {
  employee_id: string
  name: string
  score: number
  sample_language: string
}

const LANGUAGES = ['English', 'Hindi', 'Hinglish', 'Gujarati', 'Marathi', 'Tamil', 'Telugu', 'Bengali', 'Other']

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  let r: Response
  try {
    r = await fetch(`/api/voices${path}`, init)
  } catch {
    throw new Error("Can't reach the TalkIMS server. Is it running? Reload the page once it is.")
  }
  const body = r.status === 204 ? undefined : await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(body?.detail ?? `Request failed (${r.status})`)
  return body as T
}

const sendAudio = (path: string, pcm: ArrayBuffer) =>
  api<unknown>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/octet-stream' },
    body: pcm,
  })

/** Same rule the agent uses: clear winner above the threshold, otherwise no name. */
function decide(ranking: Score[], threshold: number, gap: number): Score | null {
  const [top, next] = ranking
  if (!top || top.score < threshold) return null
  if (next && top.score - next.score < gap) return null
  return top
}

/** 16 kHz mono PCM16 wrapped as a WAV file, for listening back before saving. */
function wavUrl(pcm: ArrayBuffer): string {
  const header = new DataView(new ArrayBuffer(44))
  const text = (at: number, s: string) => [...s].forEach((c, i) => header.setUint8(at + i, c.charCodeAt(0)))
  text(0, 'RIFF')
  header.setUint32(4, 36 + pcm.byteLength, true)
  text(8, 'WAVEfmt ')
  header.setUint32(16, 16, true) // fmt chunk size
  header.setUint16(20, 1, true) // PCM
  header.setUint16(22, 1, true) // mono
  header.setUint32(24, 16000, true) // sample rate
  header.setUint32(28, 32000, true) // bytes per second
  header.setUint16(32, 2, true) // bytes per frame
  header.setUint16(34, 16, true) // bits per sample
  text(36, 'data')
  header.setUint32(40, pcm.byteLength, true)
  return URL.createObjectURL(new Blob([header.buffer, pcm], { type: 'audio/wav' }))
}

/** A new recording: listen back, choose its language (required), then save or discard. */
function PendingSample({
  url,
  onSave,
  onDiscard,
}: {
  url: string
  onSave(language: string): Promise<void>
  onDiscard(): void
}) {
  const [language, setLanguage] = useState('')
  const [saving, setSaving] = useState(false)
  return (
    <div className="pending">
      <audio controls src={url} />
      <select
        aria-label="Language spoken in this sample"
        value={language}
        onChange={(e) => setLanguage(e.target.value)}
        required
      >
        <option value="" disabled>
          Choose language…
        </option>
        {LANGUAGES.map((l) => (
          <option key={l}>{l}</option>
        ))}
      </select>
      <span className="actions">
        <button
          className="btn primary"
          disabled={!language || saving}
          onClick={() => {
            setSaving(true)
            void onSave(language).finally(() => setSaving(false))
          }}
        >
          {saving ? 'Saving…' : 'Save sample'}
        </button>
        <button className="btn" disabled={saving} onClick={onDiscard}>
          Discard
        </button>
      </span>
      {!language && <p className="hint">Choose the language you spoke to save this sample.</p>}
    </div>
  )
}

/** A delete link that asks once more before acting (deletes can't be undone). */
function ConfirmButton({ label, confirm, onConfirm }: { label: string; confirm: string; onConfirm(): void }) {
  const [asking, setAsking] = useState(false)
  if (!asking) {
    return (
      <button className="link" onClick={() => setAsking(true)}>
        {label}
      </button>
    )
  }
  return (
    <span className="confirm">
      <span className="hint">{confirm}</span>
      <button className="link" onClick={() => (setAsking(false), onConfirm())}>
        Yes, delete
      </button>
      <button className="link neutral" onClick={() => setAsking(false)}>
        Cancel
      </button>
    </span>
  )
}

/** Record / Stop button with a running timer. Only one recording at a time. */
function RecordButton({
  label,
  onAudio,
  onError,
}: {
  label: string
  onAudio(pcm: ArrayBuffer): Promise<void>
  onError(message: string): void
}) {
  const [rec, setRec] = useState<Recording | null>(null)
  const [seconds, setSeconds] = useState(0)
  const [busy, setBusy] = useState(false)
  const timer = useRef<number>(0)

  async function toggle() {
    if (!rec) {
      let r: Recording
      try {
        r = await startRecording()
      } catch (e) {
        onError(`Microphone unavailable: ${e instanceof Error ? e.message : e}`)
        return
      }
      setRec(r)
      timer.current = window.setInterval(() => setSeconds(r.seconds()), 200)
      return
    }
    window.clearInterval(timer.current)
    setRec(null)
    setBusy(true)
    try {
      await onAudio(await rec.stop())
    } finally {
      setBusy(false)
      setSeconds(0)
    }
  }

  return (
    <button className={`btn ${rec ? 'danger' : ''}`} disabled={busy} onClick={() => void toggle()}>
      {busy ? 'Working…' : rec ? `Stop (${seconds.toFixed(1)} s)` : label}
    </button>
  )
}

export function VoicesTab() {
  const [data, setData] = useState<Overview | null>(null)
  // A just-recorded sample waiting for its language before it is saved.
  const [pending, setPending] = useState<{ personId: string; pcm: ArrayBuffer; url: string } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [ranking, setRanking] = useState<Score[] | null>(null)
  const [heard, setHeard] = useState(0)
  // Slider values; null until moved, meaning the agent's own setting.
  const [thresholdSet, setThreshold] = useState<number | null>(null)
  const [gapSet, setGap] = useState<number | null>(null)
  const [adding, setAdding] = useState(false)

  const load = useCallback(async () => {
    try {
      setData(await api<Overview>(''))
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e))
    }
  }, [])

  useEffect(() => {
    api<Overview>('').then(setData, (e) => setError(e instanceof Error ? e.message : String(e)))
  }, [])

  const threshold = thresholdSet ?? data?.threshold ?? 0.5
  const gap = gapSet ?? data?.gap ?? 0.08

  const guard = (fn: () => Promise<void>) => async () => {
    setError(null)
    try {
      await fn()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  const match = ranking && decide(ranking, threshold, gap)

  return (
    <div className="voices">
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}

      <section className="card">
        <h2>Who is this?</h2>
        <p className="hint">Record a few seconds of anyone speaking, in any language.</p>
        <RecordButton
          label="Record a test"
          onError={setError}
          onAudio={(pcm) =>
            guard(async () => {
              const r = (await sendAudio('/identify', pcm)) as { ranking: Score[]; seconds: number }
              setRanking(r.ranking)
              setHeard(r.seconds)
            })()
          }
        />
        {ranking && (
          <div className="result">
            <p className={`verdict ${match ? 'ok' : ''}`}>
              {match ? `Recognised: ${match.name}` : 'Not sure: the agent would not use a name'}
              <span className="hint"> · {heard} s of speech</span>
            </p>
            {ranking.length === 0 && <p className="hint">Nobody has voice samples yet.</p>}
            {ranking.map((s) => (
              <div key={s.employee_id} className="score">
                <span className="score-name">{s.name}</span>
                <span className="bar">
                  <span style={{ width: `${Math.max(0, s.score) * 100}%` }} />
                </span>
                <span className="score-value">{s.score.toFixed(2)}</span>
                <span className="hint">best sample: {s.sample_language}</span>
              </div>
            ))}
          </div>
        )}
        <div className="sliders">
          <label>
            Threshold {threshold.toFixed(2)}
            <input type="range" min={0} max={1} step={0.01} value={threshold}
              onChange={(e) => setThreshold(Number(e.target.value))} />
          </label>
          <label>
            Gap to next {gap.toFixed(2)}
            <input type="range" min={0} max={0.5} step={0.01} value={gap}
              onChange={(e) => setGap(Number(e.target.value))} />
          </label>
        </div>
        <p className="hint">
          Sliders only change this test. The agent uses {data?.threshold} and {data?.gap}.
        </p>
      </section>

      <section className="card">
        <h2>People and voice samples</h2>
        <p className="hint">
          Speak naturally for 5 to 10 seconds per sample, then listen back and pick the language
          you spoke. Add several, in different languages.
        </p>
        {data?.people.map((p) => (
          <div key={p.id} className="person">
            <div className="row-between">
              <span>
                <strong>{p.name}</strong>
                <span className="hint"> · {[p.code, p.role, p.site].filter(Boolean).join(' · ')}</span>
              </span>
              <span className="actions">
                <RecordButton
                  label="Record sample"
                  onError={setError}
                  onAudio={async (pcm) => {
                    if (pending) URL.revokeObjectURL(pending.url)
                    setPending({ personId: p.id, pcm, url: wavUrl(pcm) })
                  }}
                />
                <ConfirmButton
                  label="Delete person"
                  confirm={`Delete ${p.name} and ${p.samples.length} sample${p.samples.length === 1 ? '' : 's'}?`}
                  onConfirm={guard(async () => {
                    await api(`/people/${p.id}`, { method: 'DELETE' })
                    await load()
                  })}
                />
              </span>
            </div>
            {pending?.personId === p.id && (
              <PendingSample
                url={pending.url}
                onSave={(language) =>
                  guard(async () => {
                    await sendAudio(`/people/${p.id}/samples?language=${encodeURIComponent(language)}`, pending.pcm)
                    URL.revokeObjectURL(pending.url)
                    setPending(null)
                    await load()
                  })()
                }
                onDiscard={() => {
                  URL.revokeObjectURL(pending.url)
                  setPending(null)
                }}
              />
            )}
            {p.samples.length === 0 && pending?.personId !== p.id && (
              <p className="hint">No samples yet.</p>
            )}
            {p.samples.map((s) => (
              <div key={s.id} className="sample">
                <span className="hint">
                  {s.language} · {s.seconds} s
                </span>
                <audio controls preload="none" src={`/api/voices/samples/${s.id}/audio`} />
                <ConfirmButton
                  label="Delete"
                  confirm="Delete this sample?"
                  onConfirm={guard(async () => {
                    await api(`/samples/${s.id}`, { method: 'DELETE' })
                    await load()
                  })}
                />
              </div>
            ))}
          </div>
        ))}
        {adding ? (
          <AddPerson
            data={data}
            onDone={async (added) => {
              setAdding(false)
              if (added) await load()
            }}
            onError={setError}
          />
        ) : (
          <button className="btn" onClick={() => setAdding(true)}>
            Add person
          </button>
        )}
      </section>
    </div>
  )
}

function AddPerson({
  data,
  onDone,
  onError,
}: {
  data: Overview | null
  onDone(added: boolean): Promise<void>
  onError(message: string): void
}) {
  const [name, setName] = useState('')
  const [roleId, setRoleId] = useState('')
  const [siteId, setSiteId] = useState('')

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    try {
      await api('/people', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, role_id: roleId || null, site_id: siteId || null }),
      })
      await onDone(true)
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err))
    }
  }

  return (
    <form className="add-person" onSubmit={submit}>
      <input placeholder="Name" value={name} onChange={(e) => setName(e.target.value)} required />
      <select value={roleId} onChange={(e) => setRoleId(e.target.value)}>
        <option value="">Role (optional)</option>
        {data?.roles.map((r) => (
          <option key={r.id} value={r.id}>
            {r.name}
          </option>
        ))}
      </select>
      <select value={siteId} onChange={(e) => setSiteId(e.target.value)}>
        <option value="">Site (optional)</option>
        {data?.sites.map((s) => (
          <option key={s.id} value={s.id}>
            {s.name}
          </option>
        ))}
      </select>
      <div className="row">
        <button className="btn primary" type="submit" disabled={!name.trim()}>
          Add
        </button>
        <button className="btn" type="button" onClick={() => void onDone(false)}>
          Cancel
        </button>
      </div>
    </form>
  )
}
