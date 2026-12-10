import { type FormEvent, useCallback, useEffect, useMemo, useState } from 'react'
import {
  type AuthContext,
  type DeviceInfo,
  IdentityApiError,
  identity,
  type LoginCandidate,
} from './identityApi'
import { PinKeypad } from './PinKeypad'

type Step =
  | { kind: 'pick' }
  | { kind: 'pin'; who: LoginCandidate }
  | { kind: 'setup-code'; who: LoginCandidate }
  | { kind: 'new-pin'; who: LoginCandidate; code: string }
  | { kind: 'confirm-pin'; who: LoginCandidate; code: string; first: string }

interface Props {
  device: DeviceInfo
  notice?: string | null
  onSignedIn(ctx: AuthContext): void
  onCancel(): void
}

function lockTime(iso: string | undefined | null): string {
  if (!iso) return 'later'
  return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

function describe(e: unknown): string {
  if (!(e instanceof IdentityApiError)) return 'Something went wrong. Try again.'
  switch (e.code) {
    case 'invalid_pin': {
      const n = e.attemptsRemaining
      return n == null ? 'Incorrect PIN.' : `Incorrect PIN. ${n} attempt${n === 1 ? '' : 's'} left.`
    }
    case 'invalid_code': {
      const n = e.attemptsRemaining
      return n == null
        ? 'That setup code is not valid or has expired.'
        : `That setup code is not valid. ${n} attempt${n === 1 ? '' : 's'} left.`
    }
    case 'employee_locked':
      return `Too many incorrect attempts. Sign-in is locked until ${lockTime(e.lockedUntil)}, or ask an administrator to reset your PIN.`
    case 'device_locked':
      return `Too many incorrect attempts on this device. Try again after ${lockTime(e.lockedUntil)}.`
    default:
      return e.message
  }
}

export function SignInFlow({ device, notice, onSignedIn, onCancel }: Props) {
  const [step, setStep] = useState<Step>({ kind: 'pick' })
  const [people, setPeople] = useState<LoginCandidate[] | null>(null)
  const [loadedAt, setLoadedAt] = useState(0) // when `people` was fetched (lock badges)
  const [query, setQuery] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [blocked, setBlocked] = useState(false) // locked out: keypad disabled
  const [busy, setBusy] = useState(false)
  const [code, setCode] = useState('')
  const [attempt, setAttempt] = useState(0) // remounts the keypad after each try

  const load = useCallback(() => {
    identity
      .employees()
      .then((list) => {
        setPeople(list)
        setLoadedAt(Date.now())
      })
      .catch((e) => setError(describe(e)))
  }, [])

  useEffect(load, [load])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!people || !q) return people ?? []
    return people.filter(
      (p) => p.display_name.toLowerCase().includes(q) || p.employee_code.toLowerCase().includes(q),
    )
  }, [people, query])

  function choose(who: LoginCandidate) {
    setError(null)
    setCode('')
    const locked = who.locked_until && Date.parse(who.locked_until) > Date.now()
    setBlocked(Boolean(locked))
    if (locked) {
      setError(
        `Too many incorrect attempts. Sign-in is locked until ${lockTime(who.locked_until)}, or ask an administrator to reset your PIN.`,
      )
    }
    setStep(who.pin_set ? { kind: 'pin', who } : { kind: 'setup-code', who })
  }

  function back() {
    setError(null)
    setBlocked(false)
    setStep({ kind: 'pick' })
    load()
  }

  function fail(e: unknown, who: LoginCandidate) {
    setError(describe(e))
    setAttempt((n) => n + 1)
    if (!(e instanceof IdentityApiError)) return
    if (e.code === 'employee_locked' || e.code === 'device_locked') setBlocked(true)
    if (e.code === 'pin_setup_required') setStep({ kind: 'setup-code', who })
    if (e.code === 'invalid_code') setStep({ kind: 'setup-code', who })
  }

  const submitPin = useCallback(
    async (who: LoginCandidate, pin: string) => {
      setBusy(true)
      setError(null)
      try {
        onSignedIn(await identity.login(who.id, pin))
      } catch (e) {
        fail(e, who)
      } finally {
        setBusy(false)
      }
    },
    [onSignedIn],
  )

  const submitNewPin = useCallback(
    async (who: LoginCandidate, setupCode: string, first: string, second: string) => {
      if (first !== second) {
        setError('The two PINs did not match. Choose your PIN again.')
        setAttempt((n) => n + 1)
        setStep({ kind: 'new-pin', who, code: setupCode })
        return
      }
      setBusy(true)
      setError(null)
      try {
        onSignedIn(await identity.setupPin(who.id, setupCode, first))
      } catch (e) {
        fail(e, who)
        if (e instanceof IdentityApiError && e.code === 'weak_pin') {
          setStep({ kind: 'new-pin', who, code: setupCode })
        }
      } finally {
        setBusy(false)
      }
    },
    [onSignedIn],
  )

  return (
    <section className="auth-panel" aria-label="Sign in">
      <div className="auth-panel-head">
        <div>
          <h2>Sign in</h2>
          <p className="auth-muted">
            {device.organisation.name} · {device.label}
          </p>
        </div>
        <button type="button" className="auth-link" onClick={onCancel}>
          Continue as guest
        </button>
      </div>

      {notice && step.kind === 'pick' && <p className="auth-notice">{notice}</p>}

      {step.kind !== 'pick' && (
        <div className="auth-who">
          <span>
            <strong>{step.who.display_name}</strong>
            <span className="auth-muted"> · {step.who.employee_code}</span>
          </span>
          <button type="button" className="auth-link" onClick={back}>
            Not you?
          </button>
        </div>
      )}

      {error && (
        <div className="auth-error" role="alert">
          {error}
        </div>
      )}

      {step.kind === 'pick' && (
        <>
          <input
            className="auth-input"
            type="search"
            placeholder="Find your name or employee ID"
            aria-label="Find your name or employee ID"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            autoComplete="off"
          />
          <ul className="auth-people">
            {people === null && !error && <li className="auth-muted">Loading…</li>}
            {people !== null && filtered.length === 0 && (
              <li className="auth-muted">No matching employees.</li>
            )}
            {filtered.map((p) => (
              <li key={p.id}>
                <button type="button" className="auth-person" onClick={() => choose(p)}>
                  <span className="auth-person-name">{p.display_name}</span>
                  <span className="auth-muted">
                    {p.employee_code}
                    {p.site_name ? ` · ${p.site_name}` : ''}
                  </span>
                  {p.locked_until && Date.parse(p.locked_until) > loadedAt ? (
                    <span className="auth-badge warn">Locked</span>
                  ) : !p.pin_set ? (
                    <span className="auth-badge">Set up PIN</span>
                  ) : null}
                </button>
              </li>
            ))}
          </ul>
        </>
      )}

      {step.kind === 'pin' && (
        <PinKeypad
          key={attempt}
          title="Enter your 6-digit PIN"
          disabled={blocked}
          busy={busy}
          onComplete={(pin) => void submitPin(step.who, pin)}
        />
      )}

      {step.kind === 'setup-code' && (
        <form
          className="auth-form"
          onSubmit={(e) => {
            e.preventDefault()
            if (!code.trim()) return
            setError(null)
            setStep({ kind: 'new-pin', who: step.who, code: code.trim() })
          }}
        >
          <p>You don't have a PIN yet. Enter the one-time setup code from your administrator.</p>
          <input
            className="auth-input code"
            placeholder="XXXXX-XXXXX"
            aria-label="Setup code"
            value={code}
            onChange={(e) => setCode(e.target.value)}
            autoCapitalize="characters"
            autoComplete="one-time-code"
            spellCheck={false}
            disabled={blocked}
          />
          <button className="btn primary" type="submit" disabled={blocked || !code.trim()}>
            Next
          </button>
        </form>
      )}

      {step.kind === 'new-pin' && (
        <PinKeypad
          key={`new-${attempt}`}
          title="Choose a 6-digit PIN"
          disabled={blocked}
          onComplete={(pin) => {
            setError(null)
            setStep({ kind: 'confirm-pin', who: step.who, code: step.code, first: pin })
          }}
        />
      )}

      {step.kind === 'confirm-pin' && (
        <PinKeypad
          key={`confirm-${attempt}`}
          title="Enter the same PIN again"
          disabled={blocked}
          busy={busy}
          onComplete={(pin) => void submitNewPin(step.who, step.code, step.first, pin)}
        />
      )}

      {(step.kind === 'new-pin' || step.kind === 'confirm-pin') && (
        <p className="auth-muted auth-hint">
          Avoid repeated or consecutive digits such as 111111 or 123456. Never say your PIN out loud.
        </p>
      )}
    </section>
  )
}

interface RegisterProps {
  onRegistered(device: DeviceInfo): void
  onCancel(): void
}

export function DeviceRegistration({ onRegistered, onCancel }: RegisterProps) {
  const [code, setCode] = useState('')
  const [label, setLabel] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      onRegistered(await identity.registerDevice(code.trim(), label.trim() || undefined))
    } catch (err) {
      setError(describe(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="auth-panel" aria-label="Register this device">
      <div className="auth-panel-head">
        <h2>Register this device</h2>
        <button type="button" className="auth-link" onClick={onCancel}>
          Cancel
        </button>
      </div>
      <p>
        Employees can sign in only on registered devices. Enter the registration code from your
        administrator.
      </p>
      {error && (
        <div className="auth-error" role="alert">
          {error}
        </div>
      )}
      <form className="auth-form" onSubmit={submit}>
        <input
          className="auth-input code"
          placeholder="XXXXX-XXXXX"
          aria-label="Registration code"
          value={code}
          onChange={(e) => setCode(e.target.value)}
          autoCapitalize="characters"
          autoComplete="off"
          spellCheck={false}
        />
        <input
          className="auth-input"
          placeholder="Device name (optional)"
          aria-label="Device name"
          value={label}
          onChange={(e) => setLabel(e.target.value)}
          maxLength={120}
        />
        <button className="btn primary" type="submit" disabled={busy || !code.trim()}>
          {busy ? 'Registering…' : 'Register device'}
        </button>
      </form>
    </section>
  )
}
