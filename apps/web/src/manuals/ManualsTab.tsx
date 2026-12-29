import { useEffect, useRef, useState } from 'react'
import { accessToken } from '../auth/identityApi'
import '../voices/voices.css'

// Manuals tab: the documents the maintenance colleague (Vikram) answers from. Each upload
// goes to a Gemini File Search store, where Google chunks and indexes it.

interface Doc {
  id: string
  name: string
  bytes: number
  ready: boolean
}

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const token = await accessToken()
  if (!token) throw new Error('Sign in as an administrator or production supervisor to manage manuals.')
  let r: Response
  try {
    r = await fetch(`/api/manuals${path}`, {
      ...init,
      headers: { ...init?.headers, Authorization: `Bearer ${token}` },
    })
  } catch {
    throw new Error("Can't reach the TalkIMS server. Is it running?")
  }
  const body = r.status === 204 ? undefined : await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(body?.detail?.message ?? body?.detail ?? `Request failed (${r.status})`)
  return body as T
}

const size = (bytes: number) =>
  bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`

export function ManualsTab() {
  const [docs, setDocs] = useState<Doc[] | null>(null)
  const [busy, setBusy] = useState<string | null>('Loading…')
  const [error, setError] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)

  const run = (what: string, work: () => Promise<Doc[]>) => {
    setBusy(what)
    setError(null)
    work()
      .then(setDocs, (e: Error) => setError(e.message))
      .finally(() => setBusy(null))
  }

  useEffect(() => {
    api<Doc[]>('')
      .then(setDocs, (e: Error) => setError(e.message))
      .finally(() => setBusy(null))
  }, [])

  const upload = (files: FileList | null) => {
    const list = [...(files ?? [])]
    if (!list.length) return
    run(`Indexing ${list.map((f) => f.name).join(', ')}…`, async () => {
      let after: Doc[] = []
      for (const file of list) {
        after = await api<Doc[]>(`?name=${encodeURIComponent(file.name)}`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/octet-stream' },
          body: file,
        })
      }
      return after
    })
    if (input.current) input.current.value = ''
  }

  const remove = (doc: Doc) => {
    if (!confirm(`Delete ${doc.name}? Vikram will no longer answer from it.`)) return
    run(`Deleting ${doc.name}…`, async () => {
      await api<void>(`/${doc.id}`, { method: 'DELETE' })
      return api<Doc[]>('')
    })
  }

  return (
    <div className="voices">
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      <section className="card">
        <h2>Manuals and breakdown logs</h2>
        <p className="hint">
          Vikram, the maintenance colleague, answers machine problems only from these documents,
          and adds every fix people report. PDF, Word, text or Markdown, up to 20 MB each.
        </p>
        <input
          ref={input}
          type="file"
          accept=".pdf,.txt,.md,.docx"
          multiple
          hidden
          onChange={(e) => upload(e.target.files)}
        />
        <span className="actions">
          <button className="btn" disabled={!!busy} onClick={() => input.current?.click()}>
            Upload documents
          </button>
          {busy && <span className="hint">{busy}</span>}
        </span>
        {docs?.map((d) => (
          <div key={d.id} className="person">
            <div className="row-between">
              <span>
                <strong>{d.name}</strong>
                <span className="hint">
                  {' '}
                  · {size(d.bytes)}
                  {d.ready ? '' : ' · indexing'}
                </span>
              </span>
              <button className="link" disabled={!!busy} onClick={() => remove(d)}>
                Delete
              </button>
            </div>
          </div>
        ))}
        {docs?.length === 0 && !busy && <p className="hint">No documents yet.</p>}
      </section>
    </div>
  )
}
