import { useCallback, useEffect, useRef, useState } from 'react'
import { type AuthContext, type DeviceInfo, IdentityApiError, identity } from './identityApi'

export type IdentityState =
  | { status: 'loading' }
  | { status: 'unavailable'; message: string }
  | { status: 'unregistered' }
  | { status: 'signed-out'; device: DeviceInfo; notice: string | null }
  | { status: 'signed-in'; device: DeviceInfo; ctx: AuthContext }

const CHECK_EVERY_MS = 15_000
const ACTIVITY_THROTTLE_MS = 30_000

const END_NOTICE: Record<string, string> = {
  idle: 'You were signed out after a period of inactivity.',
  expired: 'Your session reached its time limit. Sign in again.',
  switched: 'Another employee signed in on this device.',
  logout: 'You are signed out.',
  pin_reset: 'Your PIN was reset by an administrator. Set a new PIN to continue.',
  employee_inactive: 'This employee account is no longer active.',
  admin_revoked: 'An administrator signed you out.',
  refresh_reuse: 'For your security you were signed out. Sign in again.',
}

function noticeFor(e: unknown): string {
  if (e instanceof IdentityApiError && e.reason && END_NOTICE[e.reason]) return END_NOTICE[e.reason]
  return 'Your session ended. Sign in again.'
}

/** Identity state for this browser, with idle tracking and token refresh. */
export function useIdentity() {
  const [state, setState] = useState<IdentityState>({ status: 'loading' })
  const deviceRef = useRef<DeviceInfo | null>(null)
  const idleDeadline = useRef(0)
  const absoluteDeadline = useRef(0)
  const lastPing = useRef(0)

  const enter = useCallback((device: DeviceInfo, ctx: AuthContext) => {
    deviceRef.current = device
    idleDeadline.current = Date.parse(ctx.session.idle_expires_at)
    absoluteDeadline.current = Date.parse(ctx.session.expires_at)
    lastPing.current = Date.now()
    setState({ status: 'signed-in', device, ctx })
  }, [])

  const leave = useCallback((notice: string | null) => {
    identity.forget()
    const device = deviceRef.current
    setState(device ? { status: 'signed-out', device, notice } : { status: 'unregistered' })
  }, [])

  // Startup: is this a registered device, and is there a session to restore?
  useEffect(() => {
    let cancelled = false
    ;(async () => {
      let device: DeviceInfo
      try {
        device = await identity.device()
      } catch (e) {
        if (cancelled) return
        if (e instanceof IdentityApiError && e.code === 'device_not_registered') {
          setState({ status: 'unregistered' })
        } else {
          setState({ status: 'unavailable', message: 'Sign-in is unavailable right now.' })
        }
        return
      }
      deviceRef.current = device
      try {
        const ctx = await identity.refresh() // restores the session after a reload
        if (!cancelled) enter(device, ctx)
      } catch {
        if (!cancelled) setState({ status: 'signed-out', device, notice: null })
      }
    })()
    return () => {
      cancelled = true
    }
  }, [enter])

  const signedIn = state.status === 'signed-in'

  // While signed in: keep the access token fresh and notice idle/absolute expiry.
  useEffect(() => {
    if (!signedIn) return
    const tick = async () => {
      try {
        await identity.keepFresh()
        const now = Date.now()
        if (now >= idleDeadline.current || now >= absoluteDeadline.current) {
          const ctx = await identity.session() // the server decides; 401 if it ended
          idleDeadline.current = Date.parse(ctx.session.idle_expires_at)
        }
      } catch (e) {
        if (e instanceof IdentityApiError && e.status === 401) leave(noticeFor(e))
      }
    }
    const timer = window.setInterval(() => void tick(), CHECK_EVERY_MS)
    return () => window.clearInterval(timer)
  }, [signedIn, leave])

  // Interaction with the app counts as activity (extends the idle timeout).
  useEffect(() => {
    if (!signedIn) return
    const onActivity = () => {
      const now = Date.now()
      if (now - lastPing.current < ACTIVITY_THROTTLE_MS || now >= idleDeadline.current) return
      lastPing.current = now
      identity
        .activity()
        .then(() => {
          if (state.status === 'signed-in') {
            idleDeadline.current = now + state.ctx.session.idle_timeout_seconds * 1000
          }
        })
        .catch((e) => {
          if (e instanceof IdentityApiError && e.status === 401) leave(noticeFor(e))
        })
    }
    window.addEventListener('pointerdown', onActivity)
    window.addEventListener('keydown', onActivity)
    return () => {
      window.removeEventListener('pointerdown', onActivity)
      window.removeEventListener('keydown', onActivity)
    }
  }, [signedIn, state, leave])

  const signIn = useCallback(
    (ctx: AuthContext) => {
      if (deviceRef.current) enter(deviceRef.current, ctx)
    },
    [enter],
  )

  const registered = useCallback((device: DeviceInfo) => {
    deviceRef.current = device
    setState({ status: 'signed-out', device, notice: null })
  }, [])

  const signOut = useCallback(
    async (notice: string | null = null) => {
      await identity.logout()
      leave(notice)
    },
    [leave],
  )

  return { state, signIn, signOut, registered }
}
