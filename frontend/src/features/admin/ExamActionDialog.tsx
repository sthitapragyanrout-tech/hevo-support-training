import { useState } from 'react'

import { Dialog } from '../../components/Dialog'
import { fromLocalInput, toLocalInput } from '../../lib/dateInput'
import { adminApi } from './adminApi'
import styles from './ExamActionDialog.module.css'

interface Props {
  kind: 'unlock' | 'addTime'
  learnerId: number
  learnerName: string
  quizId: number
  onDone: (message: string) => void
  onClose: () => void
}

/** One admin action on one learner's scheduled quiz: let them start until a chosen time, or give
 * them extra minutes while they are taking it. Both are recorded in the audit log. */
export function ExamActionDialog({ kind, learnerId, learnerName, quizId, onDone, onClose }: Props) {
  const [until, setUntil] = useState(() =>
    toLocalInput(new Date(Date.now() + 24 * 3600 * 1000).toISOString()),
  )
  const [minutes, setMinutes] = useState('10')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const unlock = kind === 'unlock'
  const fieldId = `exam-action-${learnerId}`

  async function confirm() {
    setProblem(null)
    setBusy(true)
    try {
      if (unlock) {
        const iso = fromLocalInput(until)
        if (!iso) throw new Error('Choose a date and time.')
        const reply = await adminApi.unlockQuiz(learnerId, quizId, iso)
        onDone(
          reply.attempt_ends_at_unlock
            ? `${learnerName} can start until then. This quiz has no time limit, so their attempt also ends then.`
            : `${learnerName} can start until then.`,
        )
      } else {
        const n = Number(minutes)
        if (!Number.isInteger(n) || n < 1) throw new Error('Enter a whole number of minutes.')
        await adminApi.extendQuiz(learnerId, quizId, n)
        onDone(`Gave ${learnerName} ${n} more ${n === 1 ? 'minute' : 'minutes'}.`)
      }
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'That didn’t work. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog
      title={unlock ? `Let ${learnerName} start the quiz` : `Give ${learnerName} more time`}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            onClick={() => void confirm()}
          >
            {unlock ? 'Allow' : 'Add time'}
          </button>
        </>
      }
    >
      <div className={styles.field}>
        <label htmlFor={fieldId}>{unlock ? 'They can start until' : 'Extra minutes'}</label>
        {unlock ? (
          <input
            id={fieldId}
            className="input"
            type="datetime-local"
            value={until}
            onChange={(e) => setUntil(e.target.value)}
          />
        ) : (
          <input
            id={fieldId}
            className="input"
            type="number"
            min={1}
            max={600}
            value={minutes}
            onChange={(e) => setMinutes(e.target.value)}
          />
        )}
        <p className={styles.hint}>
          {unlock
            ? 'Works even if the quiz hasn’t opened or has already closed. They still get the quiz’s full time limit once they start.'
            : 'Added to the time they have left now.'}
        </p>
      </div>
      {problem && (
        <p role="alert" className={styles.problem}>
          {problem}
        </p>
      )}
    </Dialog>
  )
}
