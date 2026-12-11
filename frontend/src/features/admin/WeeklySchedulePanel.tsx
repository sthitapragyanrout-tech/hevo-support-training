import { useEffect, useState } from 'react'

import { formatDay, formatRange, todayIso } from '../../lib/scheduleDates'
import { ConfirmDialog } from '../studio/ConfirmDialog'
import { adminApi, type CourseSchedule } from './adminApi'
import styles from './people.module.css'
import panel from './WeeklySchedulePanel.module.css'

interface Props {
  courseId: number
  /** May change it (the server checks too). */
  canEdit: boolean
}

/** A course's weekly schedule: which week each module opens in, counted from each learner's own
 * start date. Set here, not in Studio: it applies to every learner at once, without publishing. */
export function WeeklySchedulePanel({ courseId, canEdit }: Props) {
  const [data, setData] = useState<CourseSchedule | null>(null)
  const [start, setStart] = useState(todayIso)
  const [editing, setEditing] = useState<Record<number, number> | null>(null)
  const [clearing, setClearing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    adminApi
      .courseSchedule(courseId, start)
      .then((d) => live && setData(d))
      .catch((err) => live && setProblem(err instanceof Error ? err.message : 'Couldn’t load it.'))
    return () => {
      live = false
    }
  }, [courseId, start])

  if (!data) {
    return (
      <section className={styles.section} aria-labelledby="weekly-schedule">
        <h2 id="weekly-schedule">Weekly schedule</h2>
        {problem ? (
          <p role="alert" className={styles.problem}>
            {problem}
          </p>
        ) : (
          <p className={styles.sub}>Loading…</p>
        )}
      </section>
    )
  }

  const modules = data.modules
  const weekCount = Math.max(0, ...modules.map((m) => m.week ?? 0))

  function begin() {
    setMessage(null)
    setProblem(null)
    setEditing(
      Object.fromEntries(modules.map((m) => [m.id, data?.has_schedule ? (m.week ?? 1) : 1])),
    )
  }

  async function save() {
    if (!editing) return
    setBusy(true)
    setProblem(null)
    try {
      setData(await adminApi.saveCourseSchedule(courseId, editing, start))
      setEditing(null)
      setMessage('Saved. It applies to every learner now.')
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'That didn’t save. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  async function clear() {
    setBusy(true)
    setProblem(null)
    try {
      setData(await adminApi.clearCourseSchedule(courseId))
      setMessage('Removed. Every module is open from the start; the course order still applies.')
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'That didn’t work. Please try again.')
    } finally {
      setBusy(false)
      setClearing(false)
    }
  }

  const choices = (current: number) => {
    const top = Math.max(weekCount, ...Object.values(editing ?? {}), current) + 1
    return Array.from({ length: Math.min(top, 52) }, (_, i) => i + 1)
  }

  return (
    <section className={styles.section} aria-labelledby="weekly-schedule">
      <h2 id="weekly-schedule">Weekly schedule</h2>
      <p className={styles.sub}>
        Modules open week by week, counted from each learner’s start date. A week is{' '}
        {data.days_per_week} working days (Monday to Friday) and opens at midnight IST. The course
        order still applies. Changes reach every learner at once, without publishing; weeks already
        open for someone stay open.
      </p>

      {message && (
        <p role="status" className={styles.saved}>
          {message}
        </p>
      )}
      {problem && (
        <p role="alert" className={styles.problem}>
          {problem}
        </p>
      )}

      {editing ? (
        <>
          <ol className={panel.modules} aria-label="Modules and their weeks">
            {modules.map((m, i) => (
              <li key={m.id}>
                <label htmlFor={`week-${m.id}`}>
                  <span className={panel.number}>{String(i + 1).padStart(2, '0')}</span> {m.title}
                </label>
                <select
                  id={`week-${m.id}`}
                  className="input"
                  value={editing[m.id]}
                  onChange={(e) => setEditing({ ...editing, [m.id]: Number(e.target.value) })}
                >
                  {choices(editing[m.id]).map((w) => (
                    <option key={w} value={w}>
                      Week {w}
                    </option>
                  ))}
                </select>
              </li>
            ))}
          </ol>
          <p className={styles.sub}>
            Weeks follow the module order: a later module can’t be in an earlier week, and no week
            can be left empty.
          </p>
          <div className={panel.actions}>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => void save()}
            >
              Save schedule
            </button>
            <button type="button" className="btn btn-ghost" onClick={() => setEditing(null)}>
              Cancel
            </button>
          </div>
        </>
      ) : data.has_schedule ? (
        <>
          <div className={panel.previewFor}>
            <label htmlFor={`schedule-start-${courseId}`}>Dates for someone starting on</label>
            <input
              id={`schedule-start-${courseId}`}
              type="date"
              className="input"
              value={start}
              onChange={(e) => e.target.value && setStart(e.target.value)}
            />
          </div>
          <ol className={panel.weeks} aria-label="Weeks">
            {data.preview.weeks.map((w) => (
              <li key={w.number}>
                <div className={panel.weekHead}>
                  <strong>Week {w.number}</strong>
                  <span className={styles.sub}>
                    {w.number === 1
                      ? 'Opens on their start date'
                      : `Opens ${formatDay(w.opens_on)}`}{' '}
                    · {formatRange(w.opens_on, w.ends_on)}
                  </span>
                </div>
                <ul>
                  {modules
                    .filter((m) => m.week === w.number)
                    .map((m) => (
                      <li key={m.id}>
                        {m.title}
                        {!m.placed && (
                          <span className={styles.sub}> · new, goes with the module before it</span>
                        )}
                      </li>
                    ))}
                </ul>
              </li>
            ))}
          </ol>
          {canEdit && (
            <div className={panel.actions}>
              <button type="button" className="btn" onClick={begin}>
                Change weeks…
              </button>
              <button type="button" className="btn btn-ghost" onClick={() => setClearing(true)}>
                Remove the schedule
              </button>
            </div>
          )}
        </>
      ) : (
        <>
          <p>No weekly schedule: every module is open from the start.</p>
          {canEdit && modules.length > 0 && (
            <div className={panel.actions}>
              <button type="button" className="btn" onClick={begin}>
                Set up a weekly schedule…
              </button>
            </div>
          )}
        </>
      )}

      {clearing && (
        <ConfirmDialog
          title="Remove the weekly schedule?"
          confirmLabel="Remove the schedule"
          busy={busy}
          onCancel={() => setClearing(false)}
          onConfirm={() => void clear()}
        >
          Every module opens for every learner straight away. The course order still applies, and
          nobody’s progress changes. This is recorded in the audit log.
        </ConfirmDialog>
      )}
    </section>
  )
}
