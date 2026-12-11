import { type ReactNode, useEffect, useState } from 'react'
import './auth.css'
import { ApiError, current, type Employee, employees, type Identity, login, logout } from './identityApi'
import { PinKeypad } from './PinKeypad'

// Employee sign-in around the voice app. The voice app stays mounted (just hidden while the
// login screen shows) and still runs as a guest: linking voice to sign-in comes next.
export function AuthShell({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Identity | null | undefined>(undefined) // undefined: loading
  const [showLogin, setShowLogin] = useState(true)

  useEffect(() => {
    current().then(setMe, () => setMe(null))
  }, [])

  const signOut = async (thenLogin: boolean) => {
    await logout()
    setMe(null)
    setShowLogin(thenLogin)
  }
  const loginOpen = me === null && showLogin

  return (
    <div className="auth-shell">
      <div className="auth-bar">
        {me ? (
          <>
            <span>
              <strong>Signed in as {me.name}</strong>
              <span className="auth-muted auth-sub">
                {[me.roles.join(', '), me.site, me.organisation].filter(Boolean).join(' · ')}
              </span>
            </span>
            <span className="auth-actions">
              <button className="auth-bar-btn" onClick={() => void signOut(true)}>
                Switch user
              </button>
              <button className="auth-bar-btn danger" onClick={() => void signOut(false)}>
                Sign out
              </button>
            </span>
          </>
        ) : (
          <>
            <span className="auth-muted">{me === undefined ? 'Checking sign-in…' : 'Not signed in'}</span>
            {me === null && !showLogin && (
              <button className="auth-bar-btn" onClick={() => setShowLogin(true)}>
                Sign in
              </button>
            )}
          </>
        )}
      </div>
      {loginOpen && <LoginScreen onSignedIn={setMe} onGuest={() => setShowLogin(false)} />}
      <div className="auth-app" hidden={loginOpen}>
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
          {who ? 'Not you?' : 'Continue as guest'}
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
