import { useState } from 'react'

import { Dialog } from '../../components/Dialog'
import { formatDay, todayIso } from '../../lib/scheduleDates'
import { adminApi, type EnrollOptions, type EnrollmentRow } from './adminApi'
import styles from './people.module.css'
import page from './enrollment.module.css'

interface Common {
  onClose: () => void
  onDone: (m: string) => void
}
type Props =
  | (Common & { row: EnrollmentRow; options?: undefined; rows?: undefined })
  | (Common & { row?: undefined; options: EnrollOptions; rows?: undefined })
  | (Common & { row?: undefined; options?: undefined; rows: EnrollmentRow[] })

const WHAT_HAPPENS =
  'A course with a weekly schedule opens its weeks counting from this day. Weeks already open for them stay open, and nothing they’ve done changes.'

/** The day a learner starts, the ticked learners start, or everyone on a course and/or in a
 * group. */
export function StartDateDialog({ row, options, rows, onClose, onDone }: Props) {
  const [day, setDay] = useState(row?.starts_on ?? todayIso())
  const [course, setCourse] = useState('')
  const [group, setGroup] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  async function save() {
    setBusy(true)
    setProblem(null)
    try {
      if (row) {
        await adminApi.setStartDate(row.id, day)
        onDone(`${row.user.name} starts ${row.course.title} on ${formatDay(day)}.`)
      } else if (rows) {
        await adminApi.setStartDates({ starts_on: day, enrollment_ids: rows.map((r) => r.id) })
        onDone(`Start date set to ${formatDay(day)} for ${people(rows.length)}.`)
      } else {
        const reply = await adminApi.setStartDates({
          starts_on: day,
          course_id: course ? Number(course) : undefined,
          program_id: group ? Number(group) : undefined,
        })
        const n = reply.enrollments.length
        onDone(`Start date set to ${formatDay(day)} for ${n} enrollment${n === 1 ? '' : 's'}.`)
      }
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t change the start date.')
      setBusy(false)
    }
  }

  return (
    <Dialog
      title={
        row
          ? `Start date for ${row.user.name}`
          : rows
            ? `Start date for ${people(rows.length)}`
            : 'Set a start date for several learners'
      }
      onClose={onClose}
      actions={
        <>
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || !day || (!!options && !course && !group)}
            onClick={() => void save()}
          >
            {busy ? 'Saving…' : 'Save'}
          </button>
        </>
      }
    >
      <div className={page.stack}>
        <p className={page.note}>
          {row ? (
            <>
              On <strong>{row.course.title}</strong>.{' '}
            </>
          ) : rows ? (
            `The ${people(rows.length)} you ticked, on ${courses(rows)}. Each counts from this day on their own course. `
          ) : (
            'Everyone active on the course, in the group, or both. '
          )}
          {WHAT_HAPPENS}
        </p>
        {options && (
          <>
            <label className={styles.field}>
              <span>Course</span>
              <select className="input" value={course} onChange={(e) => setCourse(e.target.value)}>
                <option value="">Any course</option>
                {options.courses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.title}
                  </option>
                ))}
              </select>
            </label>
            <label className={styles.field}>
              <span>Group</span>
              <select className="input" value={group} onChange={(e) => setGroup(e.target.value)}>
                <option value="">Any group</option>
                {options.programs.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
          </>
        )}
        <label className={styles.field}>
          <span>Start date</span>
          <input
            type="date"
            className="input"
            value={day}
            onChange={(e) => setDay(e.target.value)}
          />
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

function people(n: number) {
  return n === 1 ? '1 person' : `${n} people`
}

function courses(rows: EnrollmentRow[]) {
  const titles = [...new Set(rows.map((r) => r.course.title))]
  return titles.length === 1 ? titles[0] : `${titles.length} courses`
}
