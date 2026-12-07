import { formatWhen } from '../catalog/activities/quizSchedule'
import type { QuizLearnerRow, QuizRunStatus } from './adminApi'

const at = (iso: string | null | undefined) => (iso ? formatWhen(Date.parse(iso)) : null)

/** Where one learner stands on a scheduled quiz, in plain words for an admin. `now` is passed in
 * so a render stays stable. */
export function examStatusText(
  status: QuizLearnerRow['release_status'],
  run: QuizRunStatus | null | undefined,
  now: number,
): string {
  const unlockedUntil = run?.unlocked_until ? Date.parse(run.unlocked_until) : null
  const retake =
    unlockedUntil !== null && unlockedUntil > now
      ? ` · may retake until ${at(run!.unlocked_until)}`
      : ''
  switch (status) {
    case 'in_progress':
      return run?.deadline ? `Taking it now · time ends ${at(run.deadline)}` : 'Taking it now'
    case 'awaiting_marks':
      return 'Submitted · waiting for mentor marks'
    case 'ready':
      return `Marked · results not published yet${retake}`
    case 'published':
      return `Results published${retake}`
    default:
      return unlockedUntil !== null && unlockedUntil > now
        ? `Not started · may start until ${at(run!.unlocked_until)}`
        : 'Not started'
  }
}

/** Which actions make sense for this learner right now. A retake is one more attempt for someone
 * marked and not passed (after the window, or with their tries used up). */
export function examActions(row: QuizLearnerRow): {
  unlock: boolean
  retake: boolean
  addTime: boolean
} {
  const status = row.release_status
  return {
    unlock: status === 'not_started' || status === undefined,
    retake: (status === 'ready' || status === 'published') && row.state !== 'completed',
    addTime: status === 'in_progress' && Boolean(row.run?.deadline),
  }
}
