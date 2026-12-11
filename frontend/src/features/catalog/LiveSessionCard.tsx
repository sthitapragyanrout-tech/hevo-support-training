import { Link } from 'react-router-dom'

import { Icon } from '../../components/Icon'
import type { LearnerLiveSession, LiveMaterial } from '../../lib/api'
import { formatWhen } from './activities/quizSchedule'
import { useCourse } from './courseContext'
import { lockHint } from './lessonState'
import styles from './LiveSessionCard.module.css'

const STATUS = { upcoming: 'Upcoming', in_progress: 'On now', ended: 'Ended' } as const

/** "Mon 14 Dec · 10:00–11:00 IST", in the schedule's time zone. */
function sessionTime(s: { starts_at: string; ends_at: string }): string {
  const zone = 'Asia/Kolkata'
  const day = new Date(s.starts_at).toLocaleDateString('en-GB', {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    timeZone: zone,
  })
  const time = (iso: string) =>
    new Date(iso).toLocaleTimeString('en-GB', {
      hour: '2-digit',
      minute: '2-digit',
      timeZone: zone,
    })
  return `${day} · ${time(s.starts_at)}–${time(s.ends_at)} IST`
}

function host(url: string | undefined): string {
  try {
    return url ? new URL(url).hostname.replace(/^www\./, '') : ''
  } catch {
    return ''
  }
}

/** An external link: it opens outside the training site, and nothing here knows whether the
 * learner finished what is there (a form, say). */
function ExternalLink({ m }: { m: LiveMaterial }) {
  return (
    <li>
      <a href={m.url} target="_blank" rel="noopener noreferrer">
        {m.title}
        <Icon name="external" size={12} />
      </a>
      {m.description && <span className={styles.description}>{m.description}</span>}
      <span className={styles.note}>{host(m.url)} · Opens outside the training site</span>
    </li>
  )
}

const KIND = { mcq: 'Quiz', manual_sim: 'Mentor-rated' } as const

/** Where the learner stands with a linked quiz or activity, in the course page's own words.
 * Its own page still decides; this only says. */
function linkNote(m: LiveMaterial): string | null {
  switch (m.state) {
    case 'locked':
      return m.lock
        ? lockHint({ title: m.lock.blocked_by_title, opensOn: m.lock.opens_on })
        : 'Opens after the work before it'
    case 'read_only':
      return 'Read only for now'
    case 'results_only':
      return 'Results only'
    case 'not_open':
      return m.opens_at ? `Opens ${formatWhen(Date.parse(m.opens_at))}` : 'Not open yet'
    case 'closed':
      return m.closes_at ? `Closed ${formatWhen(Date.parse(m.closes_at))}` : 'Closed'
    default:
      return null
  }
}

/** One of the course's own quizzes or mentor-rated activities, linking to its lesson. */
function ActivityLink({ m, basePath }: { m: LiveMaterial; basePath: string }) {
  const note = linkNote(m)
  return (
    <li>
      <Link to={`${basePath}/lessons/${m.lesson_id}`}>{m.title}</Link>
      <span className={styles.kind}>{m.activity_type ? KIND[m.activity_type] : ''}</span>
      {note && <span className={styles.note}>{note}</span>}
    </li>
  )
}

/** A live session: when, who runs it, the join link until it ends, and its links and
 * recordings. Sessions never count towards progress. */
export function LiveSessionCard({ session: s }: { session: LearnerLiveSession }) {
  // Under the course page's outlet; its lessons are under its base path.
  const basePath = (useCourse() as ReturnType<typeof useCourse> | undefined)?.basePath ?? ''
  return (
    <article className={styles.card} aria-label={`Live session: ${s.title}`}>
      <div className={styles.head}>
        <div>
          <h4 className={styles.title}>{s.title}</h4>
          <p className={styles.meta}>
            Live session · {sessionTime(s)}
            {s.trainer && ` · ${s.trainer.name}`}
          </p>
        </div>
        <span className={`${styles.status} ${s.status === 'in_progress' ? styles.live : ''}`}>
          {STATUS[s.status]}
        </span>
      </div>
      {s.join_url && (
        <p className={styles.group}>
          <a className="btn btn-primary btn-sm" href={s.join_url} target="_blank" rel="noreferrer">
            Join
          </a>
        </p>
      )}
      {s.before.length > 0 && (
        <div className={styles.group}>
          <p className={styles.groupTitle}>Before</p>
          <ul className={styles.list}>
            {s.before.map((m) => (
              <ExternalLink key={m.id} m={m} />
            ))}
          </ul>
        </div>
      )}
      {s.after.length > 0 && (
        <div className={styles.group}>
          <p className={styles.groupTitle}>After</p>
          <ul className={styles.list}>
            {s.after.map((m) =>
              m.kind === 'video' && m.video_url ? (
                <li key={m.id}>
                  {m.title}
                  <video
                    className={styles.video}
                    controls
                    preload="metadata"
                    src={m.video_url}
                    poster={m.poster_url ?? undefined}
                    aria-label={m.title}
                  />
                </li>
              ) : m.kind === 'activity' ? (
                <ActivityLink key={m.id} m={m} basePath={basePath} />
              ) : (
                <ExternalLink key={m.id} m={m} />
              ),
            )}
          </ul>
        </div>
      )}
    </article>
  )
}
