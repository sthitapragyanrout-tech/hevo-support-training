import { Link } from 'react-router-dom'

import { Icon } from '../../components/Icon'
import { formatDay } from '../../lib/scheduleDates'
import styles from './LockedLesson.module.css'

interface Props {
  basePath: string
  /** The lesson to finish first; null when that isn't shown yet. */
  blockedBy: { id: number; title: string } | null
  /** Its week hasn't opened yet: the day it does. */
  opensOn?: string | null
  /** They have done everything open so far (the server's `caught_up`). */
  caughtUp?: boolean
  /** For a week that hasn't opened: the next lesson they can do now, if any. */
  nextOpen?: { id: number; title: string } | null
}

/** What a learner sees on a lesson that isn't open yet: why, and the one thing
 * to do about it. Nothing here can record progress. */
export function LockedLesson({
  basePath,
  blockedBy,
  opensOn,
  caughtUp: allDone = false,
  nextOpen = null,
}: Props) {
  const caughtUp = Boolean(opensOn) && allDone
  return (
    <section className={styles.locked} aria-labelledby="locked-title">
      <span className={styles.badge} aria-hidden="true">
        <Icon name={caughtUp ? 'check' : 'lock'} size={18} strokeWidth={1.75} />
      </span>
      <div>
        <h2 id="locked-title">
          {caughtUp ? 'You’re all caught up for this week' : 'This lesson isn’t open yet'}
        </h2>
        {opensOn && caughtUp ? (
          <>
            <p>
              More lessons open on <strong>{formatDay(opensOn)}</strong>. Until then, look back
              over what you’ve done or explore the rest of the course.
            </p>
            <Link to={basePath} className="btn">
              Back to the course
            </Link>
          </>
        ) : opensOn && nextOpen ? (
          <>
            <p>
              It opens on <strong>{formatDay(opensOn)}</strong>. Your course opens a week at a
              time. Carry on with this week’s lessons for now.
            </p>
            <Link to={`${basePath}/lessons/${nextOpen.id}`} className="btn btn-primary">
              Go to {nextOpen.title} <Icon name="arrowRight" size={16} />
            </Link>
          </>
        ) : opensOn ? (
          <>
            <p>
              It opens on <strong>{formatDay(opensOn)}</strong>. Your course opens a week at a
              time, counted from the day you started.
            </p>
            <Link to={basePath} className="btn">
              Back to the course
            </Link>
          </>
        ) : blockedBy ? (
          <>
            <p>
              It unlocks when you complete <strong>{blockedBy.title}</strong>. Courses like this one
              go in order, so each lesson builds on the one before.
            </p>
            <Link to={`${basePath}/lessons/${blockedBy.id}`} className="btn btn-primary">
              Go to {blockedBy.title} <Icon name="arrowRight" size={16} />
            </Link>
          </>
        ) : (
          <>
            <p>
              It opens after the work before it. Courses like this one go in order, so each lesson
              builds on the one before.
            </p>
            <Link to={basePath} className="btn">
              Back to the course
            </Link>
          </>
        )}
      </div>
    </section>
  )
}
