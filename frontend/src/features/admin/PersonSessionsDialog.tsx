import { useState } from 'react'

import { Dialog } from '../../components/Dialog'
import { PageState } from '../../components/PageState'
import type { EnrollmentRow } from './adminApi'
import { liveApi, sessionWhen } from './liveApi'
import { useQuery } from './useQuery'
import styles from './people.module.css'
import page from './enrollment.module.css'

interface Props {
  row: EnrollmentRow
  onClose: () => void
  onDone: (message: string) => void
}

/** Switch live sessions off (or back on) for this one person, whatever their group says. */
export function PersonSessionsDialog({ row, onClose, onDone }: Props) {
  const loaded = useQuery(() => liveApi.personSessions(row.id), `person-sessions:${row.id}`)
  const [off, setOff] = useState<number[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const sessions = loaded.data?.sessions ?? []
  const was = sessions.filter((s) => s.switched_off).map((s) => s.id)
  const chosen = off ?? was
  const unchanged = chosen.length === was.length && was.every((id) => chosen.includes(id))

  async function save() {
    setBusy(true)
    setProblem(null)
    try {
      await liveApi.setPersonSessions(row.id, chosen)
      onDone(`Saved ${row.user.name}’s live sessions on ${row.course.title}.`)
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t save that.')
      setBusy(false)
    }
  }

  return (
    <Dialog
      title={`Live sessions for ${row.user.name}`}
      width={540}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || unchanged}
            onClick={() => void save()}
          >
            {busy ? 'Saving…' : 'Save'}
          </button>
        </>
      }
    >
      {loaded.loading ? (
        <PageState kind="loading" />
      ) : loaded.error ? (
        <PageState kind="error" title="Couldn’t load the sessions" onRetry={loaded.reload}>
          {loaded.error}
        </PageState>
      ) : sessions.length === 0 ? (
        <p className={page.note}>{row.course.title} has no live sessions.</p>
      ) : (
        <div className={page.stack}>
          <p className={page.note}>
            Untick a session to switch it off just for them. A session for another group stays
            hidden from them either way.
          </p>
          {sessions.map((s) => (
            <label key={s.id}>
              <input
                type="checkbox"
                checked={!chosen.includes(s.id)}
                onChange={(e) =>
                  setOff(e.target.checked ? chosen.filter((x) => x !== s.id) : [...chosen, s.id])
                }
              />{' '}
              {s.title}
              <span className={page.muted}>
                {' '}
                · {sessionWhen(s)}
                {!s.in_group && ' · not for their group'}
              </span>
            </label>
          ))}
        </div>
      )}
      {problem && (
        <p className={styles.problem} role="alert">
          {problem}
        </p>
      )}
    </Dialog>
  )
}
