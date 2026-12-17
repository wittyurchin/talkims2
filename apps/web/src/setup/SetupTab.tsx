import { useEffect, useState } from 'react'
import { accessToken } from '../auth/identityApi'
import '../voices/voices.css'
import './setup.css'

/** Fired after the colleagues are renamed, so the Talk page's voice picker reloads. */
export const COLLEAGUES_RENAMED = 'talkims:colleagues-renamed'

type Capability = 'general' | 'inventory' | 'hr' | 'maintenance'
interface Setup {
  links: { inventree: string; hr: string }
  colleagues: Record<Capability, { name: string; role: string }>
}

const ORDER: Capability[] = ['general', 'inventory', 'hr', 'maintenance']
// "the HR specialist" -> "HR specialist"
const role = (r: string) => r.replace(/^the /, '').replace(/^./, (c) => c.toUpperCase())

async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = await accessToken()
  let r: Response
  try {
    r = await fetch(`/api/setup${path}`, {
      ...init,
      headers: {
        ...(init.body ? { 'Content-Type': 'application/json' } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
    })
  } catch {
    throw new Error("Can't reach the TalkIMS server.")
  }
  const body = await r.json().catch(() => ({}))
  if (!r.ok) {
    const d = body?.detail
    throw new Error(typeof d === 'string' ? d : (d?.message ?? `Request failed (${r.status})`))
  }
  return body as T
}

/** Links to the business systems, and the AI colleagues' names. */
export function SetupTab({ canManage, onSignIn }: { canManage: boolean; onSignIn(): void }) {
  const [setup, setSetup] = useState<Setup | null>(null)
  const [names, setNames] = useState<Record<Capability, string> | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  function show(s: Setup) {
    setSetup(s)
    setNames({
      general: s.colleagues.general.name,
      inventory: s.colleagues.inventory.name,
      hr: s.colleagues.hr.name,
      maintenance: s.colleagues.maintenance.name,
    })
  }

  useEffect(() => {
    api<Setup>('').then(show, (e) => setError(e.message))
  }, [])

  const changed = !!setup && !!names && ORDER.some((c) => names[c].trim() !== setup.colleagues[c].name)

  async function save(e: React.FormEvent) {
    e.preventDefault()
    if (!names) return
    setBusy(true)
    setError(null)
    setDone(null)
    try {
      show(await api<Setup>('/colleagues', { method: 'PUT', body: JSON.stringify(names) }))
      window.dispatchEvent(new Event(COLLEAGUES_RENAMED))
      setDone('Saved. The next call uses the new names.')
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="voices">
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}

      <section className="card">
        <h2>Business systems</h2>
        <p className="hint">
          The systems the AI colleagues work in. Employees sign in with their employee code
          (e.g. acm-002).
        </p>
        <div className="systems">
          <a className="system" href={setup?.links.inventree} target="_blank" rel="noreferrer">
            <strong>Inventory</strong>
            <span className="hint">InvenTree · {setup?.links.inventree ?? '…'}</span>
          </a>
          <a className="system" href={setup?.links.hr} target="_blank" rel="noreferrer">
            <strong>HR</strong>
            <span className="hint">Horilla HR · {setup?.links.hr ?? '…'}</span>
          </a>
        </div>
      </section>

      <section className="card">
        <h2>AI colleagues</h2>
        <p className="hint">
          The names employees hear. Each colleague introduces themselves by name and knows the
          others by theirs. A new name applies from the next call.
        </p>
        {done && (
          <div className="done" role="status">
            {done}
          </div>
        )}
        {setup && names && (
          <form className="names" onSubmit={save}>
            {ORDER.map((c) => (
              <label key={c}>
                <span className="hint">{role(setup.colleagues[c].role)}</span>
                <input value={names[c]} maxLength={40} required disabled={!canManage || busy}
                  onChange={(e) => setNames({ ...names, [c]: e.target.value })} />
              </label>
            ))}
            {canManage ? (
              <button className="btn primary" type="submit" disabled={!changed || busy}>
                {busy ? 'Saving…' : 'Save names'}
              </button>
            ) : (
              <button className="btn" type="button" onClick={onSignIn}>
                Sign in as an admin to rename
              </button>
            )}
          </form>
        )}
      </section>
    </div>
  )
}
