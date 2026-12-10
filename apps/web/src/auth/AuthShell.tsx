import { type ReactNode, useState } from 'react'
import './auth.css'
import type { AuthContext } from './identityApi'
import { DeviceRegistration, SignInFlow } from './SignInFlow'
import { useIdentity } from './useIdentity'

function roleSummary(ctx: AuthContext): string {
  const role = ctx.roles[0]
  if (!role) return ''
  const site = role.site?.name ?? ctx.home_site?.name
  return site ? `${role.name}, ${site}` : role.name
}

// Wraps the voice app with employee identity. The voice app stays mounted (hidden while
// the sign-in screen is open) so an ongoing conversation is never cut off by it.
// Voice sessions are still anonymous: linking them to this sign-in is the next step.
export function AuthShell({ children }: { children: ReactNode }) {
  const { state, signIn, signOut, registered } = useIdentity()
  const [view, setView] = useState<'auto' | 'sign-in' | 'register' | 'app' | 'guest'>('auto')

  // A session that ended on its own (idle, revoked…) brings back the sign-in screen with
  // the reason; "Sign out" and "Continue as guest" leave the voice app in view.
  const showSignIn =
    state.status === 'signed-out' &&
    (view === 'sign-in' || view === 'auto' || (view === 'app' && state.notice !== null))
  const showRegister = state.status === 'unregistered' && view === 'register'
  const overlay = showSignIn || showRegister

  return (
    <div className="auth-shell">
      <div className="auth-bar" role="region" aria-label="Signed-in employee">
        {state.status === 'loading' && <span className="auth-muted">Checking sign-in…</span>}
        {state.status === 'unavailable' && <span className="auth-muted">{state.message}</span>}
        {state.status === 'unregistered' && (
          <>
            <span className="auth-muted">Device not registered for sign-in</span>
            {!showRegister && (
              <button type="button" className="auth-bar-btn" onClick={() => setView('register')}>
                Register
              </button>
            )}
          </>
        )}
        {state.status === 'signed-out' && (
          <>
            <span className="auth-muted">Not signed in</span>
            {!showSignIn && (
              <button type="button" className="auth-bar-btn" onClick={() => setView('sign-in')}>
                Sign in
              </button>
            )}
          </>
        )}
        {state.status === 'signed-in' && (
          <>
            <span className="auth-identity">
              <span className="auth-avatar" aria-hidden>
                {state.ctx.employee.display_name.slice(0, 1)}
              </span>
              <span>
                <span className="auth-name">Signed in as {state.ctx.employee.display_name}</span>
                <span className="auth-muted auth-sub">
                  {roleSummary(state.ctx)} · {state.ctx.organisation.name}
                </span>
              </span>
            </span>
            <span className="auth-actions">
              <button
                type="button"
                className="auth-bar-btn"
                onClick={() => {
                  setView('sign-in')
                  void signOut()
                }}
              >
                Switch user
              </button>
              <button
                type="button"
                className="auth-bar-btn danger"
                onClick={() => {
                  setView('guest')
                  void signOut()
                }}
              >
                Sign out
              </button>
            </span>
          </>
        )}
      </div>

      {showSignIn && state.status === 'signed-out' && (
        <SignInFlow
          device={state.device}
          notice={state.notice}
          onSignedIn={(ctx) => {
            signIn(ctx)
            setView('app')
          }}
          onCancel={() => setView('guest')}
        />
      )}
      {showRegister && (
        <DeviceRegistration
          onRegistered={(d) => {
            registered(d)
            setView('sign-in')
          }}
          onCancel={() => setView('app')}
        />
      )}

      {state.status === 'signed-in' && (
        <p className="auth-voice-note">
          Voice conversations are not linked to your sign-in yet and still run as a guest.
        </p>
      )}
      <div className="auth-app" hidden={overlay}>
        {children}
      </div>
    </div>
  )
}
