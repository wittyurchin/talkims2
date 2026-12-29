import { useEffect, useState } from 'react'
import { COLLEAGUES_RENAMED } from './setup/SetupTab'
import { type AgentVoicePicks, AGENT_VOICES_KEY, savedAgentVoices } from './voiceSession'

// Voice picker: which Sarvam voice (a person) each agent speaks in. Saved on this device;
// sent with each new conversation and, on Save, to the agent in a live call.

interface Catalogue {
  agents: Record<string, string> // agent -> default person
  names: Record<string, string> // agent -> colleague name (Maya, Ravi, Shruti, Vikram)
  people: Record<string, string[]> // person -> languages they have a voice in
}

const AGENTS: [string, string][] = [
  ['general', 'General'],
  ['inventory', 'Inventory'],
  ['hr', 'HR'],
  ['maintenance', 'Maintenance'],
]
const LANGUAGES: Record<string, string> = {
  en: 'English',
  hi: 'Hindi',
  enhi: 'Hinglish',
  bn: 'Bengali',
  gu: 'Gujarati',
  kn: 'Kannada',
  mr: 'Marathi',
  pa: 'Punjabi',
  ta: 'Tamil',
  te: 'Telugu',
  as: 'Assamese',
}

const title = (person: string) => person[0].toUpperCase() + person.slice(1)
const languages = (codes: string[]) => codes.map((c) => LANGUAGES[c] ?? c).join(', ')

/** onSave applies the picks (to a live call, if any) and says what happened. */
export function AgentVoices({ onSave }: { onSave(picks: AgentVoicePicks): Promise<string> }) {
  const [catalogue, setCatalogue] = useState<Catalogue | null>(null)
  const [saved, setSaved] = useState<AgentVoicePicks>(savedAgentVoices)
  const [draft, setDraft] = useState<AgentVoicePicks>(saved)
  const [status, setStatus] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    const load = () =>
      fetch('/api/agent-voices')
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
        .then(setCatalogue, () => setStatus('Could not load the voices. Is the API running?'))
    load()
    window.addEventListener(COLLEAGUES_RENAMED, load) // renamed on the Setup tab
    return () => window.removeEventListener(COLLEAGUES_RENAMED, load)
  }, [])

  if (!catalogue) {
    return (
      <details className="agent-voices">
        <summary>Agent voices</summary>
        <p className="hint">{status ?? 'Loading…'}</p>
      </details>
    )
  }

  const pick = (picks: AgentVoicePicks, agent: string) => picks[agent] ?? catalogue.agents[agent]
  const dirty = AGENTS.some(([a]) => pick(draft, a) !== pick(saved, a))
  const chosen = AGENTS.map(([a]) => pick(draft, a))
  const shared = new Set(chosen).size < chosen.length

  async function save() {
    const picks = Object.fromEntries(AGENTS.map(([a]) => [a, pick(draft, a)]))
    setBusy(true)
    try {
      localStorage.setItem(AGENT_VOICES_KEY, JSON.stringify(picks))
      setSaved(picks)
      setStatus(await onSave(picks))
    } catch (e) {
      setStatus(`Saved here, but the agent did not get it: ${e instanceof Error ? e.message : e}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <details className="agent-voices">
      <summary>
        Agent voices <span className="hint">{AGENTS.map(([a]) => title(pick(saved, a))).join(' · ')}</span>
      </summary>
      {AGENTS.map(([agent, label]) => {
        const person = pick(draft, agent)
        const has = catalogue.people[person] ?? []
        const missing = ['en', 'hi'].filter((c) => !has.includes(c))
        const fallback = has.includes('en') ? 'en' : has[0] // as the agent falls back
        return (
          <label key={agent} className="voice-row">
            <span>
              {catalogue.names[agent]} ({label})
            </span>
            <select
              value={person}
              onChange={(e) => {
                setDraft({ ...draft, [agent]: e.target.value })
                setStatus(null)
              }}
            >
              {Object.entries(catalogue.people).map(([p, langs]) => (
                <option key={p} value={p}>
                  {title(p)}
                  {p === catalogue.agents[agent] ? ' (default)' : ''} · {languages(langs)}
                </option>
              ))}
            </select>
            {missing.length > 0 && (
              <span className="hint">
                No {missing.map((c) => LANGUAGES[c]).join(' or ')} voice: those replies use
                their {LANGUAGES[fallback] ?? fallback} voice.
              </span>
            )}
          </label>
        )
      })}
      {shared && <p className="hint warn-text">Two agents share a voice: you won't hear that handoff.</p>}
      <div className="voice-actions">
        <button className="btn primary" disabled={!dirty || busy} onClick={() => void save()}>
          {busy ? 'Saving…' : 'Save voices'}
        </button>
        <button
          className="link-btn"
          onClick={() => {
            setDraft(catalogue.agents)
            setStatus(null)
          }}
        >
          Reset to defaults
        </button>
      </div>
      {status && (
        <p className="hint" role="status">
          {status}
        </p>
      )}
    </details>
  )
}
