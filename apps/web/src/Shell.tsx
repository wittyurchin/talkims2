import { type ReactNode, useEffect, useState } from 'react'
import './auth/auth.css'
import {
  ApiError,
  current,
  type Employee,
  employees,
  type Identity,
  login,
  logout,
} from './auth/identityApi'
import { PinKeypad } from './auth/PinKeypad'
import { ManualsTab } from './manuals/ManualsTab'
import { PeopleTab } from './people/PeopleTab'
import { SetupTab } from './setup/SetupTab'
import { TestsTab } from './tests/TestsTab'
import { VoicesTab } from './voices/VoicesTab'

type Tab = 'talk' | 'voices' | 'manuals' | 'setup' | 'people' | 'tests' | 'sign-in'
const LABELS = { talk: 'Talk', voices: 'Voices', manuals: 'Manuals', setup: 'Setup', people: 'People', tests: 'Tests' }

// Tabs around the voice app. Talk (the agent) never waits for sign-in; Voices enrols and
// tests voice samples; Manuals holds the documents the maintenance colleague answers from; Setup links the business systems and names the AI colleagues;
// People (admins) onboards employees; Tests lists what to try on a call; sign-in is optional. Talk stays mounted while
// another tab shows, so switching tabs never cuts off a call.
export function Shell({ children }: { children: ReactNode }) {
  const [tab, setTab] = useState<Tab>('talk')
  const [back, setBack] = useState<Tab>('talk') // where sign-in returns to
  const signIn = () => (setBack(tab), setTab('sign-in'))
  const [me, setMe] = useState<Identity | null>(null)

  useEffect(() => {
    current().then(setMe, () => setMe(null))
  }, [])

  return (
    <div className="auth-shell">
      <nav className="auth-bar">
        <span className="auth-actions" role="tablist">
          {(['talk', 'voices', 'manuals', 'setup', 'people', 'tests'] as const).map((t) => (
            <button
              key={t}
              role="tab"
              aria-selected={tab === t}
              className={`auth-bar-btn ${tab === t ? 'selected' : ''}`}
              onClick={() => setTab(t)}
            >
              {LABELS[t]}
            </button>
          ))}
        </span>
        {me ? (
          <span className="auth-actions">
            <span className="auth-muted">{me.name}</span>
            <button className="auth-link" onClick={() => void logout().then(() => setMe(null))}>
              Sign out
            </button>
          </span>
        ) : (
          <button className="auth-link" onClick={signIn}>
            Sign in
          </button>
        )}
      </nav>
      {tab === 'voices' && <VoicesTab />}
      {tab === 'manuals' && <ManualsTab />}
      {tab === 'setup' && (
        <SetupTab canManage={!!me?.permissions.includes('setup.manage')} onSignIn={signIn} />
      )}
      {tab === 'people' && (
        <PeopleTab canManage={!!me?.permissions.includes('people.manage')} onSignIn={signIn} />
      )}
      {tab === 'tests' && <TestsTab />}
      {tab === 'sign-in' && (
        <LoginScreen
          onSignedIn={(i) => {
            setMe(i)
            setTab(back)
          }}
          onGuest={() => setTab(back)}
        />
      )}
      <div className="auth-app" hidden={tab !== 'talk'}>
        {children}
      </div>
    </div>
  )
}

function LoginScreen({ onSignedIn, onGuest }: { onSignedIn(i: Identity): void; onGuest(): void }) {
  const [people, setPeople] = useState<Employee[]>([])
  const [who, setWho] = useState<Employee | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [locked, setLocked] = useState(false)
  const [busy, setBusy] = useState(false)
  const [attempt, setAttempt] = useState(0) // remounts the keypad after each try

  useEffect(() => {
    employees().then(setPeople, () => setError('Cannot reach the TalkIMS server.'))
  }, [])

  async function submit(pin: string) {
    if (!who) return
    setBusy(true)
    try {
      onSignedIn(await login(who.id, pin))
    } catch (e) {
      const d = e instanceof ApiError ? e.detail : {}
      if (e instanceof ApiError && e.code === 'wrong_pin') {
        setError(`Wrong PIN. ${d.attempts_left} attempt${d.attempts_left === 1 ? '' : 's'} left.`)
      } else if (e instanceof ApiError && e.code === 'locked') {
        const until = new Date(String(d.locked_until)).toLocaleTimeString([], { timeStyle: 'short' })
        setError(`Too many wrong PINs. Try again after ${until}, or ask an admin to reset your PIN.`)
        setLocked(true)
      } else {
        setError(e instanceof Error ? e.message : 'Sign-in failed.')
      }
      setAttempt((n) => n + 1)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="auth-panel">
      <div className="auth-panel-head">
        <h2>{who ? who.name : 'Who are you?'}</h2>
        <button
          className="auth-link"
          onClick={() => (who ? (setWho(null), setError(null), setLocked(false)) : onGuest())}
        >
          {who ? 'Not you?' : 'Cancel'}
        </button>
      </div>
      {error && (
        <div className="auth-error" role="alert">
          {error}
        </div>
      )}
      {who ? (
        <PinKeypad
          key={attempt}
          title="Enter your 6-digit PIN"
          disabled={locked}
          busy={busy}
          onComplete={(pin) => void submit(pin)}
        />
      ) : (
        <ul className="auth-people">
          {people.map((p) => (
            <li key={p.id}>
              <button className="auth-person" onClick={() => setWho(p)}>
                <span className="auth-person-name">{p.name}</span>
                <span className="auth-muted">{[p.code, p.site].filter(Boolean).join(' · ')}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
