// TalkIMS identity API client.
//
// Credentials on the browser:
// - device credential and refresh token: HttpOnly cookies set by the API (unreadable here);
// - access token: held in memory only, never in storage, sent as `Authorization: Bearer`.
// A page reload restores the session through the refresh cookie.
//
// Refresh tokens rotate on every use and the API ends the session if an old one is
// replayed, so refreshes are serialised: in-flight calls are shared, and tabs coordinate
// through the Web Locks API so they never present the same refresh token twice.

const BASE = '/api/identity'
const CLIENT_HEADERS = { 'X-TalkIMS-Client': 'web' }

export interface Site {
  id: string
  code: string
  name: string
}

export interface AuthContext {
  organisation: { id: string; name: string }
  employee: { id: string; code: string; display_name: string; locale: string }
  home_site: Site | null
  sites: Site[]
  roles: { key: string; name: string; site: Site | null }[]
  permissions: { permission: string; scope: string; site_ids: string[] }[]
  session: {
    id: string
    device_id: string
    device_kind: 'shared' | 'personal'
    created_at: string
    expires_at: string
    idle_expires_at: string
    idle_timeout_seconds: number
  }
}

export interface DeviceInfo {
  id: string
  label: string
  kind: 'shared' | 'personal'
  organisation: { id: string; name: string }
  site: Site | null
}

export interface LoginCandidate {
  id: string
  display_name: string
  employee_code: string
  site_name: string | null
  pin_set: boolean
  locked_until: string | null
}

interface TokenResponse {
  access_token: string
  access_expires_at: string
  context: AuthContext
}

export class IdentityApiError extends Error {
  readonly status: number
  readonly code: string
  readonly reason?: string
  readonly attemptsRemaining?: number | null
  readonly lockedUntil?: string

  constructor(status: number, detail: Record<string, unknown> | undefined, fallback: string) {
    super(typeof detail?.message === 'string' ? detail.message : fallback)
    this.status = status
    this.code = typeof detail?.code === 'string' ? detail.code : 'http_' + status
    this.reason = detail?.reason as string | undefined
    this.attemptsRemaining = detail?.attempts_remaining as number | null | undefined
    this.lockedUntil = detail?.locked_until as string | undefined
  }
}

async function call<T>(path: string, init: RequestInit = {}, token?: string | null): Promise<T> {
  const headers: Record<string, string> = { ...CLIENT_HEADERS }
  if (init.body) headers['Content-Type'] = 'application/json'
  if (token) headers['Authorization'] = `Bearer ${token}`
  let res: Response
  try {
    res = await fetch(BASE + path, { ...init, headers, credentials: 'same-origin' })
  } catch {
    throw new IdentityApiError(0, undefined, 'Cannot reach the TalkIMS server.')
  }
  if (res.status === 204) return undefined as T
  const body = await res.json().catch(() => undefined)
  if (!res.ok) {
    const detail = body?.detail
    throw new IdentityApiError(
      res.status,
      typeof detail === 'object' && detail !== null ? detail : undefined,
      `Request failed (${res.status}).`,
    )
  }
  return body as T
}

function withCrossTabLock<T>(fn: () => Promise<T>): Promise<T> {
  const locks = (navigator as Navigator & { locks?: LockManager }).locks
  return locks ? locks.request('talkims-identity-refresh', fn) : fn()
}

export class IdentityClient {
  private accessToken: string | null = null
  private accessExpiresAt = 0
  private refreshing: Promise<AuthContext> | null = null

  get signedIn(): boolean {
    return this.accessToken !== null
  }

  device(): Promise<DeviceInfo> {
    return call('/device')
  }

  registerDevice(code: string, label?: string): Promise<DeviceInfo> {
    return call('/devices/register', {
      method: 'POST',
      body: JSON.stringify({ code, label: label || null }),
    })
  }

  employees(): Promise<LoginCandidate[]> {
    return call('/employees')
  }

  async login(employeeId: string, pin: string): Promise<AuthContext> {
    const r = await call<TokenResponse>('/login', {
      method: 'POST',
      body: JSON.stringify({ employee_id: employeeId, pin }),
    })
    return this.accept(r)
  }

  async setupPin(employeeId: string, setupCode: string, newPin: string): Promise<AuthContext> {
    const r = await call<TokenResponse>('/pin/setup', {
      method: 'POST',
      body: JSON.stringify({ employee_id: employeeId, setup_code: setupCode, new_pin: newPin }),
    })
    return this.accept(r)
  }

  /** Rotate tokens using the refresh cookie. Concurrent callers share one request. */
  refresh(): Promise<AuthContext> {
    if (!this.refreshing) {
      this.refreshing = withCrossTabLock(async () => {
        const r = await call<TokenResponse>('/session/refresh', { method: 'POST' })
        return this.accept(r)
      })
        .catch((e) => {
          this.forget()
          throw e
        })
        .finally(() => {
          this.refreshing = null
        })
    }
    return this.refreshing
  }

  /** Current context. Passive: does not extend the idle timeout. */
  session(): Promise<AuthContext> {
    return this.authed('/session')
  }

  /** The employee interacted with the app; extends the idle timeout. */
  activity(): Promise<void> {
    return this.authed('/session/activity', { method: 'POST' })
  }

  async logout(): Promise<void> {
    const token = this.accessToken
    this.forget()
    await call('/logout', { method: 'POST' }, token).catch(() => undefined)
  }

  /** Refresh early when the access token is about to expire. */
  async keepFresh(): Promise<void> {
    if (this.accessToken && this.accessExpiresAt - Date.now() < 60_000) await this.refresh()
  }

  forget(): void {
    this.accessToken = null
    this.accessExpiresAt = 0
  }

  private accept(r: TokenResponse): AuthContext {
    this.accessToken = r.access_token
    this.accessExpiresAt = Date.parse(r.access_expires_at)
    return r.context
  }

  private async authed<T>(path: string, init: RequestInit = {}): Promise<T> {
    try {
      return await call<T>(path, init, this.accessToken)
    } catch (e) {
      if (e instanceof IdentityApiError && e.reason === 'access_token_expired') {
        await this.refresh()
        return call<T>(path, init, this.accessToken)
      }
      if (e instanceof IdentityApiError && e.status === 401) this.forget()
      throw e
    }
  }
}

export const identity = new IdentityClient()
