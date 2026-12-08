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
  // How their last attempt ended, when an admin ended it.
  const ended = run?.last_end?.how === 'ended' ? ' · ended by an administrator' : ''
  switch (status) {
    case 'in_progress':
      if (run?.paused_at) return `Paused since ${at(run.paused_at)}`
      return run?.deadline ? `Taking it now · time ends ${at(run.deadline)}` : 'Taking it now'
    case 'awaiting_marks':
      return `Submitted · waiting for mentor marks${ended}`
    case 'ready':
      return `Marked · results not published yet${ended}${retake}`
    case 'published':
      return `Results published${retake}`
    default: {
      const withdrawn =
        run?.last_end?.how === 'withdrawn' ? ` · attempt withdrawn ${at(run.last_end.at)}` : ''
      return unlockedUntil !== null && unlockedUntil > now
        ? `Not started${withdrawn} · may start until ${at(run!.unlocked_until)}`
        : `Not started${withdrawn}`
    }
  }
}

/** Which actions make sense for this learner right now. A retake is one more attempt for someone
 * marked and not passed (after the window, or with their tries used up). While they are taking
 * it: more time, pause or resume, the full time again (`timeLimit`: the quiz has one), or stop. */
export function examActions(
  row: QuizLearnerRow,
  timeLimit = false,
): {
  unlock: boolean
  retake: boolean
  addTime: boolean
  pause: boolean
  resume: boolean
  resetTime: boolean
  stop: boolean
} {
  const status = row.release_status
  const taking = status === 'in_progress'
  const paused = taking && Boolean(row.run?.paused_at)
  return {
    unlock: status === 'not_started' || status === undefined,
    retake: (status === 'ready' || status === 'published') && row.state !== 'completed',
    addTime: taking && Boolean(row.run?.deadline),
    pause: taking && !paused,
    resume: paused,
    resetTime: taking && timeLimit,
    stop: taking,
  }
}
