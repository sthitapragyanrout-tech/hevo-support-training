import { Fragment, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { Icon } from '../../components/Icon'
import { ProgressBar } from '../../components/ProgressBar'
import type { LessonStatus } from '../../components/StatusIcon'
import { activityMix } from './activityTypes'
import { CourseCertificate } from './CourseCertificate'
import { useCourse } from './courseContext'
import { parseCourseIntro } from './courseIntro'
import styles from './CourseLandingPage.module.css'
import { lessonStatus, moduleMarker, unlockHint } from './lessonState'
import { LiveSessionCard } from './LiveSessionCard'
import { nextWeek, weekByModule, weekHeading } from './weekText'
import type { LearnerLiveSession, WeekPlan } from '../../lib/api'
import { formatDay } from '../../lib/scheduleDates'
import { ModuleSection } from './ModuleSection'
import {
  firstIncompleteLesson,
  formatMinutes,
  lessonMinutes,
  pluralize,
  searchLessons,
  totalMinutes,
  type Lesson,
} from './treeUtils'
import { hasStarted } from './useProgress'

export function CourseLandingPage() {
  const { courseId, preview, basePath, root, modules, lessons, progress } = useCourse()
  const [query, setQuery] = useState('')
  // Modules the learner folded away. Filtering always shows matches.
  const [folded, setFolded] = useState<ReadonlySet<number>>(new Set())
  const allFolded = modules.length > 0 && modules.every((m) => folded.has(m.node.id))
  function toggleFolded(id: number) {
    setFolded((prev) => {
      const next = new Set(prev)
      if (!next.delete(id)) next.add(id)
      return next
    })
  }

  useEffect(() => {
    document.title = `${root.title} · Hevo Support Training`
    return () => {
      document.title = 'Hevo Support Training Platform'
    }
  }, [root.title])

  const started = hasStarted(progress)
  const doneCount = lessons.filter((l) => progress.completed.has(l.node.id)).length
  // Caught up: everything open is done and what comes next isn't shown yet (not "completed").
  const caughtUp = progress.caughtUp === true
  const allDone = lessons.length > 0 && doneCount === lessons.length && !caughtUp
  const minutes = totalMinutes(lessons)
  const serverNext = lessons.find((l) => l.node.id === progress.nextLessonId)
  const target =
    (started ? (serverNext ?? firstIncompleteLesson(lessons, progress.completed)) : null) ??
    serverNext ??
    lessons[0]
  const targetMinutes = target ? lessonMinutes(target) : null
  const { lead, outcomes } = parseCourseIntro(root.description)
  const mix = activityMix(lessons)

  // A weekly schedule: what has opened for them so far, and when the next week opens.
  const plan = progress.schedule ?? null
  const upcoming = nextWeek(plan)
  const weekOf = weekByModule(plan)
  const sessions = progress.liveSessions ?? []
  const afterModule = (id: number) => sessions.filter((x) => x.module_id === id)
  const inWeek = (n: number) => sessions.filter((x) => x.module_id === null && x.week === n)
  const loose = sessions.filter((x) => x.module_id === null && x.week === null)
  // Weeks kept only for live sessions, between module weeks `after` and `before` (exclusive).
  const sessionWeeks = (after: number, before: number) =>
    (plan?.weeks ?? []).filter((w) => w.sessions_only && w.number > after && w.number < before)
  const soFar = lessons.filter((l) => !progress.lockOf(l.node.id)?.opensOn).length
  const counting = plan && soFar < lessons.length

  const statusText = allDone
    ? 'Completed'
    : caughtUp
      ? upcoming
        ? 'All caught up for this week'
        : 'All caught up'
      : started
        ? counting
          ? `${doneCount} of ${pluralize(soFar, 'lesson')} open so far`
          : `${doneCount} of ${pluralize(lessons.length, 'lesson')} completed`
        : 'Not started'
  const duration = minutes != null ? `~${formatMinutes(minutes)}` : null
  // One quiet line for small screens (the "At a glance" column is desktop-only).
  const metaLine = [
    started ? statusText : `Not started · ${pluralize(lessons.length, 'lesson')}`,
    pluralize(modules.length, 'module'),
    duration,
  ]
    .filter(Boolean)
    .join(' · ')

  const matches = new Set(searchLessons(modules, query).map((l) => l.node.id))
  const filtering = query.trim().length > 0
  const visible = modules
    .map((m) => ({ module: m, lessons: m.lessons.filter((l) => matches.has(l.node.id)) }))
    .filter((m) => !filtering || m.lessons.length > 0)

  const statusOf = (lesson: Lesson): LessonStatus => lessonStatus(lesson, progress)

  return (
    <div>
      <header className={`ink band ${styles.hero}`}>
        <div className={`page ${styles.heroInner}`}>
          <div className={styles.intro}>
            <p className="eyebrow">Onboarding course</p>
            <h1>{root.title}</h1>
            {lead.map((p, i) => (
              <p key={i} className={i === 0 ? styles.lead : styles.more}>
                {p}
              </p>
            ))}
            <p className={styles.metaLine}>{metaLine}</p>

            {started && (
              <div className={styles.progress}>
                <ProgressBar
                  size="lg"
                  value={doneCount}
                  max={lessons.length}
                  label="Course progress"
                />
                <span>
                  {doneCount} of {lessons.length}
                  {counting && ` · ${soFar} open so far`}
                </span>
              </div>
            )}

            {caughtUp && upcoming ? (
              <div className={styles.start}>
                <p className={styles.startsWith}>
                  <strong>You’re all caught up for this week.</strong> Week {upcoming.number} opens{' '}
                  {formatDay(upcoming.opens_on)}. Until then you can revisit any lesson below.
                </p>
              </div>
            ) : caughtUp ? (
              <div className={styles.start}>
                <p className={styles.startsWith}>
                  <strong>You’re all caught up.</strong> More of the course opens soon, and it will
                  appear here. Until then you can revisit any lesson below.
                </p>
              </div>
            ) : target ? (
              <div className={styles.start}>
                <Link
                  to={`${basePath}/lessons/${target.node.id}`}
                  className={`btn btn-signal btn-lg ${styles.cta}`}
                >
                  {allDone ? 'Review course' : started ? 'Continue learning' : 'Start course'}
                  <Icon name="arrowRight" size={16} />
                </Link>
                <p className={styles.startsWith}>
                  {allDone ? (
                    'You’ve completed every lesson. Revisit any of them below.'
                  ) : (
                    <>
                      {started ? 'Up next: ' : 'Starts with '}
                      <strong>{target.node.title}</strong>
                      {targetMinutes != null && ` · ${formatMinutes(targetMinutes)}`}
                    </>
                  )}
                </p>
              </div>
            ) : (
              <p className={styles.more}>No lessons have been added yet.</p>
            )}

            {!preview && <CourseCertificate courseId={courseId} />}
          </div>

          <section className={styles.glance} aria-label="At a glance">
            <dl>
              <div>
                <dt>Status</dt>
                <dd>{statusText}</dd>
              </div>
              {duration && (
                <div>
                  <dt>Time</dt>
                  <dd>{duration}</dd>
                </div>
              )}
              <div>
                <dt>Lessons</dt>
                <dd>{`${lessons.length} in ${pluralize(modules.length, 'module')}`}</dd>
              </div>
              {mix.length > 0 && (
                <div>
                  <dt>Includes</dt>
                  <dd>{mix.join(', ')}</dd>
                </div>
              )}
            </dl>
          </section>
        </div>
      </header>

      <div className={`page ${styles.content}`}>
        <aside className={styles.side}>
          {outcomes.length > 0 && (
            <section className={styles.outcomes} aria-labelledby="outcomes-heading">
              <h2 id="outcomes-heading" className={styles.sectionHeading}>
                What you’ll learn
              </h2>
              <ul className={styles.outcomeList}>
                {outcomes.map((o) => (
                  <li key={o}>
                    <Icon name="target" size={16} />
                    {o}
                  </li>
                ))}
              </ul>
            </section>
          )}

          <nav className={styles.map} aria-label="Course map">
            <h2 className={styles.sectionHeading}>Course map</h2>
            <ol>
              {modules.map((m) => {
                const done = m.lessons.filter((l) => progress.completed.has(l.node.id)).length
                return (
                  <li key={m.node.id}>
                    <a href={`#module-${m.node.id}`}>
                      <span className={`num ${styles.mapNum}`}>{m.number}</span>
                      <span className={styles.mapTitle}>{m.node.title}</span>
                      <span className={styles.mapCount}>
                        {done}/{m.lessons.length}
                      </span>
                      <span className={styles.mapBar} aria-hidden="true">
                        <span
                          style={{
                            width: `${m.lessons.length ? (done / m.lessons.length) * 100 : 0}%`,
                          }}
                        />
                      </span>
                    </a>
                  </li>
                )
              })}
            </ol>
          </nav>
        </aside>

        <section aria-labelledby="curriculum-heading" className={styles.curriculum}>
          <div className={styles.curriculumHead}>
            <h2 id="curriculum-heading" className={styles.sectionHeading}>
              Your path through the course
            </h2>
            {modules.length > 1 && !query.trim() && (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() =>
                  setFolded(allFolded ? new Set() : new Set(modules.map((m) => m.node.id)))
                }
              >
                {allFolded ? 'Expand all' : 'Collapse all'}
              </button>
            )}
            {lessons.length > 0 && (
              <input
                type="search"
                className={styles.filter}
                placeholder="Filter lessons"
                aria-label="Filter lessons"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            )}
          </div>

          {visible.length === 0 ? (
            <p className={styles.empty}>
              {filtering
                ? `No lessons match “${query.trim()}”.`
                : 'This course has no modules yet.'}
            </p>
          ) : (
            <div>
              {visible.map(({ module, lessons: shown }, i) => {
                const week = weekOf.get(module.node.id)
                const before = i > 0 ? weekOf.get(visible[i - 1].module.node.id) : undefined
                const next =
                  i < visible.length - 1 ? weekOf.get(visible[i + 1].module.node.id) : undefined
                const lastOfWeek = week !== undefined && week !== next
                return (
                  <Fragment key={module.node.id}>
                    {plan &&
                      !filtering &&
                      week &&
                      week !== before &&
                      sessionWeeks(before?.number ?? 0, week.number).map((w) => (
                        <SessionWeek
                          key={`w${w.number}`}
                          week={w}
                          plan={plan}
                          sessions={inWeek(w.number)}
                        />
                      ))}
                    {plan && week && week !== before && (
                      <h3 className={`${styles.weekHeading} ${week.open ? '' : styles.weekLater}`}>
                        {weekHeading(week, plan)}
                      </h3>
                    )}
                    <ModuleSection
                      basePath={basePath}
                      module={module}
                      lessons={shown}
                      statusOf={statusOf}
                      lockedHintOf={(lesson) => unlockHint(lesson, progress)}
                      markerState={moduleMarker(module, progress, target?.moduleId ?? null)}
                      variant="detailed"
                      open={filtering || !folded.has(module.node.id)}
                      onToggle={filtering ? undefined : () => toggleFolded(module.node.id)}
                    />
                    {!filtering &&
                      afterModule(module.node.id).map((x) => (
                        <LiveSessionCard key={x.id} session={x} />
                      ))}
                    {!filtering &&
                      lastOfWeek &&
                      inWeek(week.number).map((x) => <LiveSessionCard key={x.id} session={x} />)}
                  </Fragment>
                )
              })}
              {plan &&
                !filtering &&
                sessionWeeks(
                  weekOf.get(visible[visible.length - 1].module.node.id)?.number ?? 0,
                  Infinity,
                ).map((w) => (
                  <SessionWeek
                    key={`w${w.number}`}
                    week={w}
                    plan={plan}
                    sessions={inWeek(w.number)}
                  />
                ))}
            </div>
          )}
          {!filtering && loose.length > 0 && (
            <section aria-labelledby="live-heading">
              <h3 id="live-heading" className={styles.weekHeading}>
                Live sessions
              </h3>
              {loose.map((x) => (
                <LiveSessionCard key={x.id} session={x} />
              ))}
            </section>
          )}
        </section>
      </div>
    </div>
  )
}

/** A week of their schedule kept only for live sessions: its heading and its sessions. */
function SessionWeek({
  week,
  plan,
  sessions,
}: {
  week: WeekPlan['weeks'][number]
  plan: WeekPlan
  sessions: LearnerLiveSession[]
}) {
  return (
    <>
      <h3 className={`${styles.weekHeading} ${week.open ? '' : styles.weekLater}`}>
        {weekHeading(week, plan)}
      </h3>
      {sessions.map((x) => (
        <LiveSessionCard key={x.id} session={x} />
      ))}
    </>
  )
}
