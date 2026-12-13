import { useEffect, useState } from 'react'
import '../voices/voices.css'
import './tests.css'
import { GROUPS } from './questions'

const TOTAL = GROUPS.reduce((n, g) => n + g.questions.length, 0)

async function send(key: string, working: boolean): Promise<void> {
  const r = await fetch('/api/checklist', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ key, working }),
  })
  if (!r.ok) throw new Error(`Request failed (${r.status})`)
}

/** Everything the voice agents can answer or do, each with a tick the team shares. */
export function TestsTab() {
  const [working, setWorking] = useState<Set<string> | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    fetch('/api/checklist')
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error())))
      .then(
        (keys: string[]) => setWorking(new Set(keys)),
        () => setError("Can't reach the TalkIMS server."),
      )
  }, [])

  function set(key: string, on: boolean) {
    const flip = (to: boolean) =>
      setWorking((prev) => {
        const next = new Set(prev)
        if (to) next.add(key)
        else next.delete(key)
        return next
      })
    setError(null)
    flip(on)
    send(key, on).catch(() => {
      flip(!on)
      setError('Could not save that tick. Try again.')
    })
  }

  const done = GROUPS.flatMap((g) => g.questions).filter((q) => working?.has(q.key)).length

  return (
    <section className="voices tests">
      <div className="row-between">
        <h2>What to test</h2>
        {working && (
          <span className="tests-count">
            {done} of {TOTAL} working
          </span>
        )}
      </div>
      <p className="hint">
        Say each line on the Talk tab. Tick it when the agent does what is expected; everyone sees the
        same ticks.
      </p>
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      {GROUPS.map((g) => (
        <div className="card" key={g.title}>
          <div className="row-between">
            <h2>{g.title}</h2>
            <span className="hint">
              {g.questions.filter((q) => working?.has(q.key)).length} of {g.questions.length}
            </span>
          </div>
          <p className="hint">{g.about}</p>
          {g.questions.map((q) => (
            <label className="tests-q" key={q.key}>
              <input
                type="checkbox"
                disabled={!working}
                checked={!!working?.has(q.key)}
                onChange={(e) => set(q.key, e.target.checked)}
              />
              <span>
                <span className="tests-say">{q.say}</span>
                <span className="hint">{q.expect}</span>
              </span>
            </label>
          ))}
        </div>
      ))}
    </section>
  )
}
