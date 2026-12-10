import { useCallback, useEffect, useState } from 'react'

export const PIN_LENGTH = 6

interface Props {
  title: string
  onComplete(pin: string): void
  disabled?: boolean
  busy?: boolean
}

const KEYS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', 'clear', '0', 'back'] as const

// On-screen keypad. The PIN lives only in this component's state until it is submitted,
// is never rendered (dots only), and never goes into an <input>, so browsers and password
// managers do not offer to save or autofill it. Remount (change `key`) to reset.
export function PinKeypad({ title, onComplete, disabled = false, busy = false }: Props) {
  const [digits, setDigits] = useState('')
  const locked = disabled || busy

  const press = useCallback(
    (key: string) => {
      if (locked) return
      let next = digits
      if (key === 'clear') next = ''
      else if (key === 'back') next = digits.slice(0, -1)
      else if (/^[0-9]$/.test(key) && digits.length < PIN_LENGTH) next = digits + key
      if (next.length === PIN_LENGTH) {
        setDigits('')
        onComplete(next)
      } else {
        setDigits(next)
      }
    },
    [locked, digits, onComplete],
  )

  // Physical keyboards (desktop, tablets with keyboards).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return
      if (/^[0-9]$/.test(e.key)) press(e.key)
      else if (e.key === 'Backspace') press('back')
      else if (e.key === 'Escape') press('clear')
      else return
      e.preventDefault()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [press])

  return (
    <div className="auth-keypad">
      <p className="auth-keypad-title" id="pin-title">
        {title}
      </p>
      <div
        className="auth-dots"
        role="status"
        aria-labelledby="pin-title"
        aria-label={`${digits.length} of ${PIN_LENGTH} digits entered`}
      >
        {Array.from({ length: PIN_LENGTH }, (_, i) => (
          <span key={i} className={`auth-dot ${i < digits.length ? 'filled' : ''}`} />
        ))}
      </div>
      <div className="auth-keys" aria-busy={busy}>
        {KEYS.map((k) => (
          <button
            key={k}
            type="button"
            className={`auth-key ${k.length > 1 ? 'aux' : ''}`}
            disabled={locked || (k === 'back' && digits.length === 0)}
            onClick={() => press(k)}
            aria-label={k === 'back' ? 'Delete last digit' : k === 'clear' ? 'Clear' : k}
          >
            {k === 'back' ? '⌫' : k === 'clear' ? 'Clear' : k}
          </button>
        ))}
      </div>
    </div>
  )
}
