import { useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'

import { PageState } from '../../components/PageState'
import { useCan } from '../../lib/capabilities'
import { CAN } from '../../lib/capabilityKeys'
import { ConfirmDialog } from '../studio/ConfirmDialog'
import { AdminPage } from './AdminPage'
import { ProgressBar } from '../../components/ProgressBar'
import { formatDay } from '../../lib/scheduleDates'
import { OutlineLayout, ProgressOutline } from '../catalog/ProgressOutline'
import { ProgressScores } from '../catalog/ProgressScores'
import { RATED_STATUS } from '../catalog/progressLabels'
import { debugLabStatus, debugLabWhere, incidentTime } from '../catalog/activities/debugLabFormat'
import {
  adminApi,
  type EnrolledCourse,
  type LearnerActivity,
  type LearnerDetail,
  type QuizIntegrity,
} from './adminApi'
import type { DebugLabItem } from '../../lib/api'
import { CertificatePanel } from './CertificatePanel'
import { ScorecardPanel } from './ScorecardPanel'
import { ExamStatus } from './ExamStatus'
import { CaseActions } from './CaseActions'
import { formatDateTime, percent, statusLabel, typeLabel, untilText } from './format'
import { useQuery } from './useQuery'
import styles from './results.module.css'

/** One line per exam-mode attempt: how often the learner left the quiz. The API sends this only to
 * people allowed to see it, so nothing renders for anyone else. */
function integrityLines(a: LearnerActivity): string[] {
  const rows: [string, QuizIntegrity][] = a.attempts.flatMap((t) =>
    t.integrity ? [[`Attempt ${t.number}`, t.integrity] as [string, QuizIntegrity]] : [],
  )
  if (a.awaiting_integrity) {
    rows.push([`Attempt ${a.awaiting_integrity.number} (awaiting review)`, a.awaiting_integrity])
  }
  return rows.map(([label, record]) => `${label}: ${leftText(record)}`)
}

const times = (n: number) => (n === 1 ? 'once' : `${n} times`)

function leftText(record: QuizIntegrity): string {
  const reopened = record.reopens ? ` · reopened the quiz ${times(record.reopens)}` : ''
  return awayText(record) + reopened
}

function awayText(record: QuizIntegrity): string {
  const { left_count, away_seconds, tab_switches, window_switches, trips } = record
  if (left_count === null) return 'leaving the quiz not reported'
  if (left_count === 0) return 'didn’t leave the quiz'
  const parts: string[] = []
  if (tab_switches) parts.push(`switched tab ${times(tab_switches)}`)
  if (window_switches) parts.push(`clicked into another window ${times(window_switches)}`)
  parts.push(`${duration(away_seconds ?? 0)} away`)
  const questions = [...new Set(trips.map((t) => t.question).filter((q) => q !== null))].sort(
    (a, b) => (a ?? 0) - (b ?? 0),
  )
  if (questions.length > 0) parts.push(`while on ${questions.map((q) => `Q${q}`).join(', ')}`)
  return parts.join(' · ')
}

function duration(seconds: number): string {
  if (seconds < 60) return `${seconds} s`
  const minutes = Math.floor(seconds / 60)
  const rest = seconds % 60
  return rest ? `${minutes} min ${rest} s` : `${minutes} min`
}

export function LearnerDetailPage() {
  const { userId = '' } = useParams()
  const [searchParams] = useSearchParams()
  const canEnroll = useCan(CAN.manageEnrollments)
  const canReset = useCan(CAN.manageAttempts)
  const canManageReviews = useCan(CAN.manageReviews)
  const canReview = useCan(CAN.rateSimulations)
  const { data, loading, error, errorStatus, reload } = useQuery(
    () => adminApi.learner(userId),
    `learner-${userId}`,
  )
  const [resetting, setResetting] = useState<LearnerActivity | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  if (loading) return <PageState kind="loading" />
  if (errorStatus === 404) return <PageState kind="empty" title="Learner not found" />
  if (error || !data) {
    return (
      <PageState kind="error" title="Couldn’t load this learner" onRetry={reload}>
        {error}
      </PageState>
    )
  }

  // The course picked in the side panel, or the one they came from on the Dashboard.
  const focus = Number(searchParams.get('course')) || null
  const selected =
    data.enrolled.find((c) => c.course_id === focus) ??
    data.enrolled.find((c) => c.started && c.lessons_done < c.lessons_total) ??
    data.enrolled[0] ??
    null
  const current = new Set(data.enrolled.map((c) => c.version_id))
  const byVersion = new Map(data.courses.map((c) => [c.version_id, c]))
  const earlier = data.courses.filter((c) => !current.has(c.version_id))
  const detail = selected ? byVersion.get(selected.version_id) : undefined
  const withActivities = new Set(detail?.activities.map((a) => a.lesson_id))
  const switchedOff = detail?.switched_off ?? []

  /** `readOnly`: a record only (work in a switched-off module), so no exam or reset actions. */
  const activityList = (list: LearnerActivity[], showLesson = true, readOnly = false) => (
    <ul className={styles.activities}>
      {list.map((a) => (
        <li key={a.id} id={`activity-${a.id}`} className={styles.activity}>
          <div className={styles.activityHead}>
            <div className={styles.activityMain}>
              <p className={styles.activityTitle}>{a.title}</p>
              <p className={styles.sub}>
                {showLesson && `${a.lesson} · `}
                {typeLabel(a.type)} · {a.required ? 'Required' : 'Optional'}
              </p>
            </div>
            <span className={`${styles.status} ${styles[`s_${a.state}`]}`}>
              {a.awaiting_review
                ? 'Awaiting review'
                : a.marked_by
                  ? 'Marked complete'
                  : statusLabel(a.state, a.type)}
            </span>
          </div>
          {(a.scored || a.watch || a.marked_by || a.sim || a.rated || a.debug_lab) && (
            <div className={styles.facts}>
              {a.scored && (
                <span className={styles.score}>
                  {a.best_score === null ? '—' : `Best ${percent(a.best_score)}`}
                  <span className={styles.sub}>
                    {a.attempts.length}
                    {a.max_attempts > 0 ? ` of ${a.max_attempts}` : ''} attempts
                  </span>
                  {integrityLines(a).map((line) => (
                    <span key={line} className={styles.sub}>
                      {line}
                    </span>
                  ))}
                </span>
              )}
              {a.marked_by && (
                <span className={styles.score}>
                  Marked complete by {a.marked_by.name}
                  <span className={styles.sub}>{formatDateTime(a.marked_by.at)}</span>
                </span>
              )}
              {a.watch && !a.marked_by && (
                <span className={styles.score}>
                  {a.watch.watched_fraction === null
                    ? a.state === 'completed'
                      ? 'Confirmed by the learner'
                      : 'Not confirmed yet'
                    : `Watched ${percent(a.watch.watched_fraction)}`}
                  {a.watch.needs_review && (
                    <span className={styles.sub}>
                      Worth a look: {a.watch.reasons.join('; ').toLowerCase()}
                    </span>
                  )}
                </span>
              )}
              {a.sim && (
                <span className={styles.score}>
                  {a.sim.finished === 0
                    ? 'No tickets finished yet'
                    : `${a.sim.finished} of ${a.sim.required} tickets · average ${Number((a.sim.average_raw ?? 0).toFixed(2))} / 5`}
                  <span className={styles.sub}>
                    {a.sim.skips > 0
                      ? `${a.sim.skips} ${a.sim.skips === 1 ? 'question' : 'questions'} skipped`
                      : 'none skipped'}
                  </span>
                </span>
              )}
              {a.rated && (
                <span className={styles.score}>
                  {RATED_STATUS[a.rated.status]}
                  <span className={styles.sub}>
                    {a.rated.revisions} {a.rated.revisions === 1 ? 'revision' : 'revisions'}
                    {a.rated.last_score != null
                      ? ` · last rated ${Number(a.rated.last_score.toFixed(2))} / 5`
                      : ''}
                  </span>
                  {a.rated.due_at &&
                    !['passed', 'waived', 'not_passed'].includes(a.rated.status) && (
                      <span className={styles.sub}>
                        {a.rated.overdue ? 'Overdue — was due ' : 'Due '}
                        {formatDateTime(a.rated.due_at)}
                      </span>
                    )}
                  {a.rated.needs_attention && (
                    <span className={styles.sub}>
                      Needs attention: {a.rated.unsuccessful} reviews have asked for changes
                    </span>
                  )}
                  {a.rated.closed_reason && a.rated.close_note && (
                    <span className={styles.sub}>Note: {a.rated.close_note}</span>
                  )}
                </span>
              )}
              {a.debug_lab && <DebugLabFacts d={a.debug_lab} completed={a.state === 'completed'} />}
            </div>
          )}
          {a.rated?.waiting && (
            <p className={styles.note}>
              Waiting for a review — {untilText(a.rated.waiting.review_due_at).text}
              {a.rated.waiting.escalated
                ? ' · open to any mentor'
                : a.rated.waiting.assigned_mentor
                  ? ` · with ${a.rated.waiting.assigned_mentor}`
                  : ' · in the shared pool'}
              {(canReview || canManageReviews) && (
                <>
                  {' · '}
                  <Link to={`/admin/ratings/${a.rated.waiting.id}`}>Open the review</Link>
                </>
              )}
            </p>
          )}
          {a.schedule && !readOnly && <ExamStatus activity={a} />}
          {!readOnly &&
            ((a.rated && canManageReviews) || (a.scored && canReset && a.attempts.length > 0)) && (
              <div className={styles.activityActions}>
                {a.rated && canManageReviews && (
                  <CaseActions
                    caseId={a.rated.case_id}
                    status={a.rated.status}
                    onDone={() => reload()}
                  />
                )}
                {a.scored && canReset && a.attempts.length > 0 && (
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() => setResetting(a)}
                  >
                    Reset attempts
                  </button>
                )}
              </div>
            )}
          {a.sim && a.sim.sessions.length > 0 && (
            <ol className={styles.attempts} aria-label={`Practice tickets for ${a.title}`}>
              {a.sim.sessions.map((t, i) => (
                <li key={t.id}>
                  <Link to={`/admin/results/sessions/${t.id}`}>
                    {t.abandon_reason === 'skipped'
                      ? 'Skipped question'
                      : `Ticket ${a.sim!.sessions.slice(0, i + 1).filter((x) => x.abandon_reason !== 'skipped').length}`}
                  </Link>
                  <strong>{t.raw === null ? '—' : `${Number(t.raw.toFixed(2))} / 5`}</strong>
                  <span className={t.passed ? styles.s_completed : styles.sub}>
                    {t.state === 'finished'
                      ? t.passed
                        ? 'Above the pass mark'
                        : 'Below the pass mark'
                      : t.state === 'abandoned'
                        ? t.abandon_reason === 'skipped'
                          ? `Skipped${t.skip_reason ? ` (${t.skip_reason.replace(/_/g, ' ')})` : ''}`
                          : 'Ended without a score'
                        : 'In progress'}
                    {t.repeated ? ' · seen before' : ''}
                  </span>
                  <span className={styles.sub}>
                    {formatDateTime(t.started_at)}
                    {t.needs_review
                      ? ` · worth a look: ${t.reasons.join(', ').replace(/_/g, ' ')}`
                      : ''}
                  </span>
                </li>
              ))}
            </ol>
          )}
          {a.attempts.length > 0 && (
            <ol className={styles.attempts} aria-label={`Attempts at ${a.title}`}>
              {a.attempts.map((t) => (
                <li key={t.number}>
                  <span>Attempt {t.number}</span>
                  <strong>{percent(t.score)}</strong>
                  <span className={t.passed ? styles.s_completed : styles.sub}>
                    {t.correct} of {t.total} · {t.passed ? 'Passed' : 'Not passed'}
                  </span>
                  <span className={styles.sub}>{formatDateTime(t.submitted_at)}</span>
                  {t.review_id != null && (
                    <Link
                      to={`/admin/ratings/quiz/${t.review_id}`}
                      aria-label={`View breakdown of attempt ${t.number} at ${a.title}`}
                    >
                      View breakdown
                    </Link>
                  )}
                </li>
              ))}
            </ol>
          )}
        </li>
      ))}
    </ul>
  )

  /** The detailed list, filed under the same modules and lessons as the side panel. */
  const grouped = (course: EnrolledCourse, list: LearnerActivity[]) => {
    const inModules = new Set(course.modules.flatMap((m) => m.lessons.map((l) => l.id)))
    const rest = list.filter((a) => !inModules.has(a.lesson_id))
    return (
      <div className={styles.grouped}>
        {course.modules.map((m) => {
          const lessons = m.lessons.filter((l) => withActivities.has(l.id))
          if (lessons.length === 0) return null
          return (
            <div key={m.id} className={styles.groupModule}>
              <h4 className={styles.groupModuleTitle}>{m.title}</h4>
              {lessons.map((l) => (
                <div key={l.id} id={`lesson-${l.id}`} className={styles.groupLesson}>
                  <h5 className={styles.groupLessonTitle}>{l.title}</h5>
                  {activityList(
                    list.filter((a) => a.lesson_id === l.id),
                    false,
                  )}
                </div>
              ))}
            </div>
          )
        })}
        {rest.length > 0 && (
          <div className={styles.groupModule}>
            <h4 className={styles.groupModuleTitle}>Outside their modules</h4>
            {activityList(rest)}
          </div>
        )}
      </div>
    )
  }

  async function reset(learner: LearnerDetail, activity: LearnerActivity) {
    setBusy(true)
    setProblem(null)
    try {
      await adminApi.resetAttempts(learner.id, activity.id)
      setResetting(null)
      reload()
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t reset the attempts.')
      setResetting(null)
    } finally {
      setBusy(false)
    }
  }

  return (
    <AdminPage
      eyebrow="Results · Dashboard"
      title={data.name}
      hint={
        <>
          {data.email}
          {data.employee_id ? ` · ${data.employee_id}` : ''}
        </>
      }
      actions={
        <Link to="/admin/results/dashboard" className="btn">
          Dashboard
        </Link>
      }
    >
      {problem && (
        <p role="alert" className={styles.problem}>
          {problem}
        </p>
      )}

      {data.enrolled.length === 0 && (
        <p className={styles.quiet}>{data.name} isn’t enrolled on a course right now.</p>
      )}

      {selected && (
        <OutlineLayout
          panel={
            <ProgressOutline
              label={`Courses for ${data.name}`}
              courses={data.enrolled}
              selected={selected}
              courseHref={(id) => `/admin/results/learners/${userId}?course=${id}`}
              lessonHref={(id) => (withActivities.has(id) ? `#lesson-${id}` : null)}
              anchors
            />
          }
        >
          <CourseView
            key={selected.enrollment_id}
            course={selected}
            learner={data}
            canManage={canEnroll}
            onChanged={reload}
          >
            <h3 className={`${styles.blockTitle} ${styles.sectionTitle}`}>
              Activities, attempts and ratings
            </h3>
            {detail && detail.activities.length > 0 ? (
              grouped(selected, detail.activities)
            ) : (
              <p className={styles.quiet}>Nothing started on this course yet.</p>
            )}
            {switchedOff.length > 0 && (
              <section aria-labelledby="switched-off">
                <h3 id="switched-off" className={`${styles.blockTitle} ${styles.sectionTitle}`}>
                  Switched-off modules and lessons
                </h3>
                <p className={styles.switchedNote}>
                  What {data.name} did in modules or lessons that have since been switched off for
                  them. Kept for the record; it doesn’t count towards this course’s progress or scores.
                </p>
                <div className={styles.grouped}>
                  {[...new Set(switchedOff.map((a) => a.module ?? ''))].map((title) => (
                    <div key={title} className={styles.groupModule}>
                      <h4 className={styles.groupModuleTitle}>{title}</h4>
                      {activityList(
                        switchedOff.filter((a) => (a.module ?? '') === title),
                        true,
                        true,
                      )}
                    </div>
                  ))}
                </div>
              </section>
            )}
          </CourseView>
        </OutlineLayout>
      )}

      {earlier.length > 0 && (
        <details className={styles.earlier}>
          <summary>
            Earlier versions and past courses ({earlier.length})
            <span className={styles.sub}>
              Work done on a version they have since moved off, or a course they left. Kept for the
              record; it doesn’t count towards their current progress.
            </span>
          </summary>
          {earlier.map((course) => (
            <section key={`${course.course_id}-${course.version}`} className={styles.course}>
              <header className={styles.courseHead}>
                <h2>
                  {course.title} <span className={styles.sub}>version {course.version}</span>
                </h2>
                <p>
                  {course.lessons_completed} of {course.lessons_total} lessons completed
                </p>
              </header>
              {activityList(course.activities)}
            </section>
          ))}
        </details>
      )}

      {resetting && (
        <ConfirmDialog
          title="Reset these attempts?"
          confirmLabel="Reset attempts"
          busy={busy}
          onCancel={() => setResetting(null)}
          onConfirm={() => void reset(data, resetting)}
        >
          This deletes {data.name}’s {resetting.attempts.length}{' '}
          {resetting.attempts.length === 1 ? 'attempt' : 'attempts'} at “{resetting.title}”, so they
          can take it again. If a lesson was completed because of this quiz, it is reopened. The
          reset is recorded in the audit log.
        </ConfirmDialog>
      )}
    </AdminPage>
  )
}

/** One enrolled course on the staff view: the same overview and score tables as the learner's
 * My progress (plus the mentor's score and the certificate panel), then the detail below. */
function CourseView({
  course,
  learner,
  canManage,
  onChanged,
  children,
}: {
  course: EnrolledCourse
  learner: LearnerDetail
  canManage: boolean
  onChanged: () => void
  children: React.ReactNode
}) {
  const cert = learner.certificates.find((c) => c.course_id === course.course_id)
  return (
    <section className={styles.courseView} aria-labelledby={`course-${course.enrollment_id}`}>
      <header className={styles.courseHead}>
        <div>
          <h2 id={`course-${course.enrollment_id}`}>{course.title}</h2>
          <p className={styles.sub}>
            Version {course.version}
            {course.group ? ` · Group ${course.group.name}` : ' · No group'}
            {course.schedule &&
              ` · Start date ${formatDay(course.schedule.starts_on)} · ${
                course.schedule.current
                  ? `week ${course.schedule.current} of ${course.schedule.weeks.length}`
                  : 'no week open yet'
              }`}
          </p>
        </div>
        <div className={styles.courseStats}>
          {!course.started ? (
            <span>Not started · {course.lessons_total} lessons</span>
          ) : (
            <>
              <span>
                {course.lessons_done} of {course.lessons_total} lessons
                {course.lessons_awaiting_review > 0 &&
                  ` · ${course.lessons_awaiting_review} waiting for marks`}
              </span>
              <ProgressBar
                value={course.lessons_done}
                max={course.lessons_total}
                label={`${course.title} progress`}
              />
            </>
          )}
          <span className={styles.sub}>
            Quiz score {course.quiz_score === null ? '—' : percent(course.quiz_score)}
            {course.next_lesson && ` · next: ${course.next_lesson.title}`}
          </span>
        </div>
      </header>
      {course.scorecard && <ScorecardPanel card={course.scorecard} />}
      <CertificatePanel
        learner={learner.name}
        standing={course.certification}
        lessonsLeft={course.required_lessons_left}
        cert={cert ?? null}
        canManage={canManage}
        onChanged={onChanged}
      />
      {course.quizzes.length +
        course.practice.length +
        course.rated.length +
        (course.debug_lab?.length ?? 0) >
        0 && <h3 className={`${styles.blockTitle} ${styles.sectionTitle}`}>Scores</h3>}
      <ProgressScores
        course={course}
        hrefOf={(item) => `#activity-${item.activity_id}`}
        anchors
        staff
      />
      {children}
    </section>
  )
}

/** A Debug Lab activity for staff: where it stands, the trainer's score, and each incident. */
function DebugLabFacts({ d, completed }: { d: DebugLabItem; completed: boolean }) {
  return (
    <span className={styles.score}>
      {debugLabStatus(d, completed)}
      {d.score != null && ` · score ${percent(d.score)} (${d.graded} graded)`}
      <span className={styles.sub}>
        {debugLabWhere(d)}
        {d.updated_at ? ` · reported ${formatDateTime(d.updated_at)}` : ' · nothing reported yet'}
      </span>
      {d.incidents.map((i) => (
        <span key={i.id} className={styles.sub}>
          {i.id} {i.title} · {i.status}
          {i.score != null && i.max ? ` · ${Number(i.score.toFixed(2))} / ${i.max}` : ''}
          {incidentTime(i) ? ` · ${incidentTime(i)}` : ''}
        </span>
      ))}
    </span>
  )
}
