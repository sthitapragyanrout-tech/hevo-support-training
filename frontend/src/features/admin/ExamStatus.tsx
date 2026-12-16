import { useState } from 'react'
import { Link } from 'react-router-dom'

import { formatWhen } from '../catalog/activities/quizSchedule'
import type { LearnerActivity } from './adminApi'
import styles from './results.module.css'

const at = (iso: string) => formatWhen(Date.parse(iso))

/** A scheduled quiz on the admin learner page: where this learner's attempt stands, in plain
 * words, and a link to the quiz's results page, where the exam is run from. */
export function ExamStatus({ activity }: { activity: LearnerActivity }) {
  // When the page was drawn; it reloads after changes, so this stays current enough.
  const [drawnAt] = useState(() => Date.now())
  if (!activity.schedule) return null
  const run = activity.run ?? null
  const line = run?.in_progress
    ? run.paused_at
      ? `Paused since ${at(run.paused_at)}`
      : run.deadline
        ? `Taking it now · time ends ${at(run.deadline)}`
        : 'Taking it now'
    : run?.unlocked_until && Date.parse(run.unlocked_until) > drawnAt
      ? `May start until ${at(run.unlocked_until)}`
      : run?.last_end?.how === 'withdrawn'
        ? `Last attempt withdrawn ${at(run.last_end.at)}`
        : run?.last_end?.how === 'ended'
          ? `Last attempt ended by an administrator ${at(run.last_end.at)}`
          : null
  return (
    <p className={styles.sub}>
      {line && <>{line} · </>}
      <Link to={`/admin/results/quizzes/${activity.id}`}>Manage this quiz</Link>
    </p>
  )
}
