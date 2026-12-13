// TalkIMS identity API. Tokens live in sessionStorage (cleared when the tab closes);
// a random device id in localStorage ties sessions to this browser.

export interface Identity {
  name: string
  employee_code: string
  organisation: string
  site: string | null
  roles: string[]
  permissions: string[]
}

export interface Employee {
  id: string
  name: string
  code: string
  site: string | null
}

export class ApiError extends Error {
  code: string
  detail: Record<string, unknown>
  constructor(detail: Record<string, unknown>, status: number) {
    super(String(detail.message ?? `Request failed (${status})`))
    this.code = String(detail.code ?? status)
    this.detail = detail
  }
}

const TOKENS = 'talkims.tokens'

function deviceId(): string {
  let id = localStorage.getItem('talkims.device')
  if (!id) localStorage.setItem('talkims.device', (id = crypto.randomUUID()))
  return id
}

async function call<T>(path: string, body?: unknown, token?: string, post = body !== undefined): Promise<T> {
  const res = await fetch(`/api/identity${path}`, {
    method: post ? 'POST' : 'GET',
    headers: {
      ...(body !== undefined && { 'Content-Type': 'application/json' }),
      ...(token && { Authorization: `Bearer ${token}` }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (res.status === 204) return undefined as T
  const json = await res.json().catch(() => ({}))
  if (!res.ok) throw new ApiError(json.detail ?? {}, res.status)
  return json as T
}

function save(t: { access_token: string; refresh_token: string; identity: Identity }): Identity {
  sessionStorage.setItem(TOKENS, JSON.stringify(t))
  return t.identity
}

const saved = () => JSON.parse(sessionStorage.getItem(TOKENS) ?? 'null')

export const employees = () => call<Employee[]>('/employees')

export const login = async (employeeId: string, pin: string) =>
  save(await call('/login', { employee_id: employeeId, pin, device_id: deviceId() }))

let pending: Promise<Identity | null> | null = null

/** The signed-in identity, refreshing the access token if it expired; null if signed out.
 *  Concurrent calls share one request, so a refresh token is never used twice. */
export function current(): Promise<Identity | null> {
  return (pending ??= fetchCurrent().finally(() => (pending = null)))
}

async function fetchCurrent(): Promise<Identity | null> {
  const t = saved()
  if (!t) return null
  try {
    return await call<Identity>('/me', undefined, t.access_token)
  } catch (e) {
    if (!(e instanceof ApiError) || e.code !== 'token_expired') throw e
    return save(await call('/refresh', { refresh_token: t.refresh_token }))
  }
}

/** A current access token (refreshed if it expired), or null if signed out. */
export async function accessToken(): Promise<string | null> {
  await current().catch(() => null)
  return saved()?.access_token ?? null
}

export async function logout() {
  const t = saved()
  sessionStorage.removeItem(TOKENS)
  if (t) await call('/logout', undefined, t.access_token, true).catch(() => undefined)
}
