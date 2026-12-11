import { useRef, useState, type FocusEvent, type FormEvent } from 'react'

import { Icon } from '../../components/Icon'
import styles from './InlineAdd.module.css'

interface Props {
  /** Button text, e.g. "Add lesson". */
  label: string
  placeholder: string
  onAdd: (title: string) => Promise<void>
  disabled?: boolean
  /** A thin "+ Insert … here" between items: quiet until hovered or focused (always shown on
   * touch). Closes after one add, so focus can move to the new item. */
  insert?: boolean
  /** What the button says to a screen reader, e.g. "Insert a module after Basics". */
  ariaLabel?: string
}

/** "+ Add lesson" that turns into a one-line title field in place. Enter
 * adds and stays open for the next one; Esc closes. Clicking or tabbing away
 * adds what was typed and closes, or just closes when nothing was typed. */
export function InlineAdd({ label, placeholder, onAdd, disabled, insert, ariaLabel }: Props) {
  const [open, setOpen] = useState(false)
  const [title, setTitle] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)

  if (disabled) return null

  function close() {
    setOpen(false)
    setTitle('')
    setError(null)
  }

  /** Add the typed title; `andClose` closes the field afterwards, otherwise it stays
   * open (with focus) for the next one. A failure keeps it open with the error. */
  async function save(andClose: boolean) {
    setBusy(true)
    setError(null)
    try {
      await onAdd(title.trim())
      setTitle('')
      if (andClose) setOpen(false)
      else input.current?.focus()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Couldn’t add that.')
    } finally {
      setBusy(false)
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!title.trim()) return
    await save(Boolean(insert))
  }

  function leave(event: FocusEvent<HTMLFormElement>) {
    // Still inside (the Add button), or already saving: nothing to do.
    if (busy || event.currentTarget.contains(event.relatedTarget as Node | null)) return
    if (title.trim()) void save(true)
    else close()
  }

  if (!open) {
    const button = (
      <button
        type="button"
        className={insert ? styles.insert : styles.open}
        aria-label={ariaLabel}
        onClick={() => setOpen(true)}
      >
        <Icon name="plus" size={insert ? 12 : 14} /> {label}
      </button>
    )
    return insert ? <div className={styles.slot}>{button}</div> : button
  }

  return (
    <form className={styles.form} onSubmit={submit} onBlur={leave}>
      <input
        ref={input}
        className={styles.input}
        value={title}
        placeholder={placeholder}
        aria-label={ariaLabel ?? label}
        autoFocus
        disabled={busy}
        maxLength={255}
        onChange={(e) => setTitle(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') close()
        }}
      />
      <button type="submit" className={styles.go} disabled={busy || !title.trim()}>
        Add
      </button>
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
    </form>
  )
}
