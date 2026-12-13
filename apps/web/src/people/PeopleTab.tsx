import { useCallback, useEffect, useState } from 'react'
import { accessToken } from '../auth/identityApi'
import { ConfirmButton } from '../voices/VoicesTab'
import '../voices/voices.css'
import './people.css'

type System = 'inventree' | 'hr'
interface Person {
  id: string
  name: string
  code: string
  role: string | null
  site: string | null
  has_pin: boolean
  pin: string | null // demo: always shown to admins
  accounts: Record<System, boolean | null> // null: that system can't be reached
  errors: Partial<Record<System, string>>
}
interface Option {
  id: string
  name: string
}
interface Overview {
  people: Person[]
  roles: Option[]
  sites: Option[]
}

const SYSTEMS: [System, string][] = [
  ['inventree', 'InvenTree'],
  ['hr', 'HR'],
]

async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = await accessToken()
  let r: Response
  try {
    r = await fetch(`/api${path}`, {
      ...init,
      headers: {
        ...(init.body ? { 'Content-Type': 'application/json' } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
    })
  } catch {
    throw new Error("Can't reach the TalkIMS server.")
  }
  const body = r.status === 204 ? undefined : await r.json().catch(() => ({}))
  if (!r.ok) {
    const d = body?.detail
    throw new Error(typeof d === 'string' ? d : (d?.message ?? `Request failed (${r.status})`))
  }
  return body as T
}

/** Onboard employees: one form makes them in TalkIMS (with their PIN), InvenTree and HR. */
export function PeopleTab({ canManage, onSignIn }: { canManage: boolean; onSignIn(): void }) {
  const [data, setData] = useState<Overview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState<string | null>(null)
  const [pinFor, setPinFor] = useState<string | null>(null)

  const load = useCallback(async () => setData(await api<Overview>('/people')), [])

  useEffect(() => {
    if (canManage) load().catch((e) => setError(e.message))
  }, [canManage, load])

  const guard = (fn: () => Promise<void>) => async () => {
    setError(null)
    setDone(null)
    try {
      await fn()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  if (!canManage) {
    return (
      <div className="voices">
        <section className="card">
          <h2>People</h2>
          <p className="hint">
            Adding people gives them a PIN and accounts in InvenTree and HR, so only an admin
            can do it.
          </p>
          <button className="btn primary" onClick={onSignIn}>
            Sign in as an admin
          </button>
        </section>
      </div>
    )
  }

  const report = (p: Person) => {
    const failed = SYSTEMS.filter(([s]) => p.accounts[s] !== true).map(([, label]) => label)
    setDone(
      failed.length
        ? `${p.name} is ${p.code}, PIN ${p.pin}. Not yet in ${failed.join(' and ')}: use “Create missing accounts” when it is back.`
        : `${p.name} is ${p.code}, PIN ${p.pin}: it works in TalkIMS, and they can sign in to InvenTree and HR as ${p.code.toLowerCase()}.`,
    )
  }

  return (
    <div className="voices">
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      {done && (
        <div className="done" role="status">
          {done}
        </div>
      )}

      <section className="card">
        <h2>Add a person</h2>
        <p className="hint">
          They get the next employee code, their PIN for sensitive requests, and the same
          code as their login in InvenTree and HR. Then record their voice on the Voices tab.
        </p>
        <AddPerson
          data={data}
          onAdd={(body) =>
            guard(async () => {
              const p = await api<Person>('/people', { method: 'POST', body: JSON.stringify(body) })
              await load()
              report(p)
            })()
          }
        />
      </section>

      <section className="card">
        <h2>People</h2>
        {!data && <p className="hint">Loading…</p>}
        {data?.people.map((p) => {
          const missing = SYSTEMS.some(([s]) => p.accounts[s] !== true)
          return (
            <div key={p.id} className="person">
              <div className="row-between">
                <span>
                  <strong>{p.name}</strong>
                  <span className="hint"> · {[p.code, p.role, p.site].filter(Boolean).join(' · ')}</span>
                </span>
                <span className="actions">
                  <button className="link neutral" onClick={() => setPinFor(pinFor === p.id ? null : p.id)}>
                    {p.has_pin ? 'Change PIN' : 'Set PIN'}
                  </button>
                  <ConfirmButton
                    label="Remove"
                    confirm={`Remove ${p.name}? Their InvenTree and HR logins are switched off.`}
                    onConfirm={guard(async () => {
                      await api(`/people/${p.id}`, { method: 'DELETE' })
                      await load()
                    })}
                  />
                </span>
              </div>
              <div className="accounts">
                <span className={`chip ${p.has_pin ? 'ok' : 'missing'}`}>
                  TalkIMS{p.has_pin ? '' : ' · no PIN'}
                </span>
                {p.pin && <span className="chip pin">PIN {p.pin}</span>}
                {SYSTEMS.map(([s, label]) => (
                  <span key={s} className={`chip ${p.accounts[s] === true ? 'ok' : p.accounts[s] === false ? 'missing' : 'unknown'}`}
                    title={p.accounts[s] === null ? `${label} can't be reached` : undefined}>
                    {label}
                    {p.accounts[s] === false && ' · missing'}
                    {p.accounts[s] === null && ' · ?'}
                  </span>
                ))}
                {missing && (
                  <button
                    className="link"
                    onClick={guard(async () => {
                      const r = await api<Person>(`/people/${p.id}/accounts`, { method: 'POST' })
                      await load()
                      report(r)
                    })}
                  >
                    Create missing accounts
                  </button>
                )}
              </div>
              {pinFor === p.id && (
                <PinForm
                  onSave={(pin) =>
                    guard(async () => {
                      await api(`/identity/employees/${p.id}/pin`, {
                        method: 'POST',
                        body: JSON.stringify({ pin }),
                      })
                      setPinFor(null)
                      await load()
                      setDone(`${p.name}'s new PIN is set.`)
                    })()
                  }
                  onCancel={() => setPinFor(null)}
                />
              )}
            </div>
          )
        })}
      </section>
    </div>
  )
}

function PinFields({ onChange }: { onChange(pin: string | null): void }) {
  const [pin, setPin] = useState('')
  const [again, setAgain] = useState('')
  const digits = (v: string) => v.replace(/\D/g, '').slice(0, 6)
  useEffect(() => onChange(pin.length === 6 && pin === again ? pin : null), [pin, again, onChange])
  return (
    <>
      <input type="text" inputMode="numeric" autoComplete="new-password" placeholder="6-digit PIN"
        value={pin} onChange={(e) => setPin(digits(e.target.value))} required />
      <input type="text" inputMode="numeric" autoComplete="new-password" placeholder="PIN again"
        value={again} onChange={(e) => setAgain(digits(e.target.value))} required />
      {again.length === 6 && pin !== again && <p className="hint">The two PINs don't match.</p>}
    </>
  )
}

function AddPerson({
  data,
  onAdd,
}: {
  data: Overview | null
  onAdd(body: { name: string; role_id: string | null; site_id: string | null; pin: string }): Promise<void>
}) {
  const [name, setName] = useState('')
  const [roleId, setRoleId] = useState('')
  const [siteId, setSiteId] = useState('')
  const [pin, setPin] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [form, setForm] = useState(0) // remounts the PIN fields to clear them

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (!pin) return
    setBusy(true)
    await onAdd({ name, role_id: roleId || null, site_id: siteId || null, pin })
    setBusy(false)
    setName('')
    setForm((n) => n + 1)
  }

  return (
    <form className="add-person" onSubmit={submit}>
      <input placeholder="Full name" value={name} onChange={(e) => setName(e.target.value)} required />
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
      <PinFields key={form} onChange={setPin} />
      <button className="btn primary" type="submit" disabled={!name.trim() || !pin || busy}>
        {busy ? 'Adding… (creating their accounts)' : 'Add person'}
      </button>
    </form>
  )
}

function PinForm({ onSave, onCancel }: { onSave(pin: string): void; onCancel(): void }) {
  const [pin, setPin] = useState<string | null>(null)
  return (
    <form className="add-person" onSubmit={(e) => (e.preventDefault(), pin && onSave(pin))}>
      <PinFields onChange={setPin} />
      <div className="row">
        <button className="btn primary" type="submit" disabled={!pin}>
          Save PIN
        </button>
        <button className="btn" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  )
}
