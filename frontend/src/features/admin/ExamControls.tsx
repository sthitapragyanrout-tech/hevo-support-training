import { useState } from 'react'

import { fromLocalInput, toLocalInput } from '../../lib/dateInput'
import { formatWhen } from '../catalog/activities/quizSchedule'
import { adminApi, type LearnerActivity } from './adminApi'
import styles from './ExamControls.module.css'

interface Props {
  learnerId: number
  activity: LearnerActivity
  /** `progress.manage_exams`: may unlock and extend (the server checks too). */
  canManage: boolean
  onDone: () => void
}

const when = (iso: string | null) => (iso ? formatWhen(Date.parse(iso)) : null)

/** A scheduled quiz on the admin learner page: where this learner's attempt stands, and the two
 * overrides an admin may use (both logged): let them start outside the window until a chosen
 * time, or give an attempt in progress more minutes. */
export function ExamControls({ learnerId, activity, canManage, onDone }: Props) {
  const [open, setOpen] = useState<'unlock' | 'extend' | null>(null)
  const [until, setUntil] = useState(() =>
    toLocalInput(new Date(Date.now() + 24 * 3600 * 1000).toISOString()),
  )
  const [minutes, setMinutes] = useState('10')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)
  // When the page was drawn; the page reloads after every change, so this stays current enough.
  const [drawnAt] = useState(() => Date.now())

  const plan = activity.schedule
  if (!plan) return null
  const run = activity.run ?? null
  const unlockedUntil = run?.unlocked_until ? Date.parse(run.unlocked_until) : null
  const unlocked = unlockedUntil !== null && unlockedUntil > drawnAt

  const lines = [
    run?.in_progress
      ? [
          `In progress since ${when(run.started_at)}`,
          run.deadline ? `ends ${when(run.deadline)}` : 'no time limit',
          run.saved_at ? `last saved ${when(run.saved_at)}` : null,
        ]
          .filter(Boolean)
          .join(' · ')
      : null,
    unlocked ? `Unlocked for them until ${when(run!.unlocked_until)}` : null,
  ].filter(Boolean) as string[]

  async function act(task: () => Promise<string | null>) {
    setBusy(true)
    setProblem(null)
    setNote(null)
    try {
      setNote(await task())
      setOpen(null)
      onDone()
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'That didn’t work. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className={styles.exam}>
      {lines.map((line) => (
        <p key={line} className={styles.line}>
          {line}
        </p>
      ))}
      {canManage && (
        <div className={styles.buttons}>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            aria-expanded={open === 'unlock'}
            onClick={() => setOpen(open === 'unlock' ? null : 'unlock')}
          >
            Unlock for this learner
          </button>
          {run?.in_progress && run.deadline && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              aria-expanded={open === 'extend'}
              onClick={() => setOpen(open === 'extend' ? null : 'extend')}
            >
              Extend time
            </button>
          )}
        </div>
      )}
      {open === 'unlock' && (
        <form
          className={styles.form}
          onSubmit={(e) => {
            e.preventDefault()
            const iso = fromLocalInput(until)
            if (!iso) return setProblem('Choose a date and time.')
            void act(async () => {
              const reply = await adminApi.unlockQuiz(learnerId, activity.id, iso)
              return reply.attempt_ends_at_unlock
                ? 'Unlocked. This quiz has no time limit, so their attempt ends at the unlock time.'
                : 'Unlocked.'
            })
          }}
        >
          <label htmlFor={`unlock-${activity.id}`}>They may start until</label>
          <input
            id={`unlock-${activity.id}`}
            className="input"
            type="datetime-local"
            value={until}
            onChange={(e) => setUntil(e.target.value)}
          />
          <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
            Unlock
          </button>
        </form>
      )}
      {open === 'extend' && (
        <form
          className={styles.form}
          onSubmit={(e) => {
            e.preventDefault()
            const n = Number(minutes)
            if (!Number.isInteger(n) || n < 1) return setProblem('Enter whole minutes.')
            void act(async () => {
              await adminApi.extendQuiz(learnerId, activity.id, n)
              return `Added ${n} ${n === 1 ? 'minute' : 'minutes'}.`
            })
          }}
        >
          <label htmlFor={`extend-${activity.id}`}>Extra minutes</label>
          <input
            id={`extend-${activity.id}`}
            className="input"
            type="number"
            min={1}
            max={600}
            value={minutes}
            onChange={(e) => setMinutes(e.target.value)}
          />
          <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
            Extend
          </button>
        </form>
      )}
      {problem && (
        <p role="alert" className={styles.problem}>
          {problem}
        </p>
      )}
      {note && (
        <p role="status" className={styles.line}>
          {note}
        </p>
      )}
    </div>
  )
}
