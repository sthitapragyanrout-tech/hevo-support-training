import { useState } from 'react'

import { Dialog } from '../../components/Dialog'
import { adminApi, type EnrollmentRow, type Person } from './adminApi'
import styles from './people.module.css'
import page from './enrollment.module.css'

interface Common {
  mentors: Person[]
  onClose: () => void
  onDone: (message: string) => void
}
type Props =
  | (Common & { row: EnrollmentRow; rows?: undefined })
  | (Common & { row?: undefined; rows: EnrollmentRow[] })

/** Who rates a learner's mentor-rated work on their course — one learner, or the ticked ones,
 * all or nothing. Blank means the shared pool. */
export function MentorDialog({ row, rows, mentors, onClose, onDone }: Props) {
  const [mentor, setMentor] = useState(row?.mentor ? String(row.mentor.id) : '')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const learners = row ? [row] : rows
  const learnerIds = new Set(learners.map((r) => r.user.id))
  const chosen = mentors.find((m) => String(m.id) === mentor)?.name
  const titles = [...new Set(learners.map((r) => r.course.title))]
  const where = titles.length === 1 ? titles[0] : `${titles.length} courses`
  const many = rows ? (rows.length === 1 ? '1 person' : `${rows.length} people`) : ''

  async function save() {
    setBusy(true)
    setProblem(null)
    try {
      if (row) {
        await adminApi.setMentor(row.id, mentor ? Number(mentor) : null)
        onDone(
          mentor
            ? `${row.user.name}’s mentor for ${row.course.title} is now ${chosen}.`
            : `${row.user.name}’s work on ${row.course.title} now goes to the shared pool.`,
        )
      } else {
        await adminApi.setMentors(
          rows.map((r) => r.id),
          mentor ? Number(mentor) : null,
        )
        onDone(
          mentor
            ? `${chosen} is now the mentor for ${many} on ${where}.`
            : `Work from ${many} on ${where} now goes to the shared pool.`,
        )
      }
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t change the mentor.')
      setBusy(false)
    }
  }

  return (
    <Dialog
      title={row ? `Mentor for ${row.user.name}` : `Mentor for ${many}`}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            onClick={() => void save()}
          >
            {busy ? 'Saving…' : 'Save'}
          </button>
        </>
      }
    >
      <div className={page.stack}>
        <p className={page.note}>
          On <strong>{where}</strong>. Waiting work is re-routed to the new mentor; work already
          rated is left alone.
          {rows && ' If any one of them can’t have this mentor, nothing is changed for anyone.'}
        </p>
        <label className={styles.field}>
          <span>Mentor</span>
          <select
            className="input"
            aria-label="Mentor"
            value={mentor}
            onChange={(e) => setMentor(e.target.value)}
          >
            <option value="">No mentor — shared pool</option>
            {mentors
              .filter((m) => !learnerIds.has(m.id))
              .map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name}
                </option>
              ))}
          </select>
        </label>
        {problem && (
          <p className={styles.problem} role="alert">
            {problem}
          </p>
        )}
      </div>
    </Dialog>
  )
}
