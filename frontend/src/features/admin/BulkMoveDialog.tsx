import { useEffect, useState } from 'react'

import { Dialog } from '../../components/Dialog'
import { PageState } from '../../components/PageState'
import { adminApi, type BulkMovePerson, type EnrollmentRow } from './adminApi'
import styles from './people.module.css'
import page from './enrollment.module.css'

interface Props {
  rows: EnrollmentRow[]
  onClose: () => void
  onDone: (message: string) => void
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

/** Move the ticked people to the newest published version of their course, whatever version each
 * is on now. Shows what would happen to each first; anyone who can't be moved (already on the
 * newest, a practice ticket running…) is left out and told why, and the rest go ahead. */
export function BulkMoveDialog({ rows, onClose, onDone }: Props) {
  const [people, setPeople] = useState<BulkMovePerson[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    adminApi
      .bulkMovePreview(rows.map((r) => r.id))
      .then((r) => live && setPeople(r.people))
      .catch((err) => live && setError(err instanceof Error ? err.message : 'Couldn’t load.'))
    return () => {
      live = false
    }
    // Looked at once, when the dialog opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const movable = people?.filter((p) => p.can_apply) ?? []
  const stuck = people?.filter((p) => !p.can_apply) ?? []

  async function move() {
    setBusy(true)
    setProblem(null)
    try {
      const targets = Object.fromEntries(movable.map((p) => [p.id, p.to_version_id as number]))
      const r = await adminApi.bulkMove(
        movable.map((p) => p.id),
        targets,
      )
      const left = r.skipped.length
      onDone(
        `Moved ${plural(r.moved, 'person', 'people')} to the newest version.` +
          (left
            ? ` ${plural(left, 'person was', 'people were')} left as they were: ${r.skipped
                .map((s) => `${s.name} (${s.reason})`)
                .join('; ')}`
            : ''),
      )
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t move them.')
      setBusy(false)
    }
  }

  return (
    <Dialog
      title={`Move ${plural(rows.length, 'person', 'people')} to the newest version`}
      width={560}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || movable.length === 0}
            onClick={() => void move()}
          >
            {busy ? 'Moving…' : `Move ${plural(movable.length, 'person', 'people')}`}
          </button>
        </>
      }
    >
      {error ? (
        <PageState kind="error" title="Couldn’t check them">
          {error}
        </PageState>
      ) : !people ? (
        <PageState kind="loading" />
      ) : (
        <div className={page.stack}>
          <p className={page.note}>
            Each person moves to the newest published version of their course, whichever version
            they are on now. Work on activities that didn’t change is carried over; work on changed
            ones stays on the old version as history, and they do those afresh. To carry results
            across a changed activity, move that person on their own (the arrow icon in their row).
          </p>
          {movable.length > 0 && (
            <ul className={page.menu} aria-label="Will be moved">
              {movable.map((p) => (
                <li key={p.id} className={page.note}>
                  <strong>{p.name}</strong> · {p.course}: version {p.from} → {p.to}
                </li>
              ))}
            </ul>
          )}
          {stuck.length > 0 && (
            <>
              <p className={page.note}>
                <strong>Left as they are:</strong>
              </p>
              <ul className={page.menu} aria-label="Won’t be moved">
                {stuck.map((p) => (
                  <li key={p.id} className={page.muted}>
                    <strong>{p.name}</strong> · {p.course}: {p.blockers[0]}
                  </li>
                ))}
              </ul>
            </>
          )}
          {problem && (
            <p className={styles.problem} role="alert">
              {problem}
            </p>
          )}
        </div>
      )}
    </Dialog>
  )
}
